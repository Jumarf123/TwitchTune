"""Additional lyrics sources; no shared cookies between providers."""
import base64
import hashlib
import hmac
import json
import re
import time
from datetime import datetime,timezone
from email.utils import parsedate_to_datetime
import math
from html.parser import HTMLParser
from urllib.parse import urlparse,urlencode,quote,unquote
from difflib import SequenceMatcher
import requests
from lyrics import LYRICS_VERSIONS, LyricsError, lyric_search_title, plain_text, normalized, song_query
from network_route import youtube_network_options


class Silent:
    def debug(self,*_): pass
    def warning(self,*_): pass
    def error(self,*_): pass


class GeniusHTML(HTMLParser):
    VOID={'br','img','input','hr','meta','link','source','wbr','area','base','embed','param','track','col'}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack=[];self.parts=[];self.title=[];self.credits=[]
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag == 'meta' and attrs.get('property') == 'og:title':
            label = attrs.get('content') or ''
            self.title.append(label)
            self.credits.append(genius_heading_artist(label))
        if not self.parts and tag == 'a':
            artist_link = re.fullmatch(r'(?:https://(?:www\.)?genius\.com)?/artists/([^/?#]+)',
                                       attrs.get('href') or '')
            if artist_link:
                self.credits.append(unquote(artist_link[1]))
        active=self.stack[-1][1] if self.stack else False
        skip=self.stack[-1][2] if self.stack else False
        active=active or attrs.get('data-lyrics-container')=='true' or 'lyrics' in attrs.get('class','').split()
        skip=skip or attrs.get('data-exclude-from-selection')=='true' or tag in ('script','style','button')
        if active and not skip and tag in ('br','p','div'):
            self.parts.append('\n')
        if tag not in self.VOID:self.stack.append((tag,active,skip))
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in self.VOID:self.handle_endtag(tag)
    def handle_endtag(self,tag):
        for index in range(len(self.stack)-1,-1,-1):
            if self.stack[index][0]==tag:
                _,active,skip=self.stack[index]
                if active and not skip and tag in ('div','p'):self.parts.append('\n')
                del self.stack[index:];break
    def handle_data(self,text):
        if self.stack and self.stack[-1][1] and not self.stack[-1][2]:self.parts.append(text)
        if self.stack and self.stack[-1][0] == 'title':self.title.append(text)
    def text(self):
        text=plain_text({'plainLyrics':''.join(self.parts)})
        text=re.sub(r'\n{3,}','\n\n',text)
        return re.sub(r'(?:\n|^)\d*\s*Embed\s*$','',text).strip()[:60_000]


def genius_url(url):
    if not isinstance(url,str):return ''
    try:
        parsed=urlparse(url)
        if (parsed.scheme=='https' and parsed.hostname in ('genius.com','www.genius.com')
                and not parsed.username and not parsed.password and parsed.port in (None,443)
                and re.fullmatch(r'/[^/\\\s]{1,350}-lyrics', parsed.path.rstrip('/'))):
            return 'https://genius.com'+parsed.path.rstrip('/')
    except ValueError:
        pass
    return ''


# Genius often adds an English title in parentheses to a Russian original.
# Keep performance/version labels: a translated title is not a translated song.
def genius_title_variants(title):
    variants = [normalized(title)]
    match = re.fullmatch(r'(.+?)\s*[([]([^()\[\]]+)[)\]]', title.strip())
    if match:
        base, alias = match.groups()
        if (re.search(r'[А-Яа-яЁё]', base) and re.search(r'[A-Za-z]', alias) and
                not re.search(r'[А-Яа-яЁё]', alias) and
                not set(normalized(alias).split()) & LYRICS_VERSIONS):
            variants.append(normalized(base))
            variants.append(normalized(alias))
    return variants


def genius_heading_artist(heading):
    parts = re.split(r'\s+[–—]\s+', heading, maxsplit=1)
    return parts[0] if len(parts) == 2 else ''


def genius_result_matches(label, credits, artist, title, *, direct=False):
    """Match the song title independently from the uploader's featured-artist suffix."""
    primary, featured = lyric_search_title(artist, title)
    variants = genius_title_variants(title) + genius_title_variants(primary)
    words = normalized(label)
    if not any(name and (f' {name} ' in f' {words} ' or (len(name.replace(' ', '')) >= 6 and
               re.search(r'(?<!\w)' + r'\s*'.join(map(re.escape, name.split())) + r'(?!\w)', words)))
               for name in variants):
        return False
    if set(words.split()) & LYRICS_VERSIONS != set(normalized(primary).split()) & LYRICS_VERSIONS:
        return False
    people = set(normalized(credits).split())
    requested = set(normalized(artist).split())
    guests = set(normalized(featured).split())
    return direct or bool(requested and requested <= people) or (guests <= people if guests else not requested)


def genius_artist_score(artist, record):
    names = []
    primary = record.get('primary_artist')
    if isinstance(primary, dict) and isinstance(primary.get('name'), str):
        names.append(primary['name'])
    for field in ('primary_artists', 'featured_artists'):
        people = record.get(field)
        if isinstance(people, list):
            names.extend(p['name'] for p in people if isinstance(p, dict) and isinstance(p.get('name'), str))
    if isinstance(record.get('artist_names'), str):
        names.append(record['artist_names'])
    expected = normalized(artist)
    score = max((SequenceMatcher(None, expected, normalized(name)).ratio() for name in names), default=0)
    def tokens(value):
        return set(normalized(value).split()) - {'and', 'feat', 'ft', 'featuring', 'with', 'и'}
    requested, credited = tokens(artist), tokens(' '.join(names))
    if requested and requested <= credited:
        score = 1
    return (score if artist else 1), ', '.join(dict.fromkeys(names))


class GeniusVerificationRequired(LyricsError):
    """The HTTP reader cannot confirm the page. Offer the interactive browser."""


class GeniusBusy(GeniusVerificationRequired):
    """Allow manual navigation, but do not assume there is a CAPTCHA."""


class GeniusProvider:
    def __init__(self):
        self.blocked_until = 0
        self.challenge = False

    browser_fetch = None

    def fetch(self, url, params=None, cancelled=lambda:False):
        try:
            return self._http(url, params, cancelled)
        except GeniusBusy:
            raise
        except GeniusVerificationRequired:
            if self.browser_fetch and not cancelled():
                body = self.browser_fetch('Genius', url, params, cancelled)
                if body is not None:
                    return body
            raise

    def _http(self, url, params, cancelled):
        if time.monotonic()<self.blocked_until:
            if self.challenge:
                raise GeniusVerificationRequired('Genius ограничил доступ к странице.')
            raise LyricsError('Genius временно недоступен.')
        deadline=time.monotonic()+15
        try:
            with requests.get(url,params=params,stream=True,timeout=(3,7),headers={'User-Agent':'TwitchTune/0.9 lyrics reader','Accept':'application/json,text/html'}) as response:
                if response.headers.get('cf-mitigated') == 'challenge':
                    raise GeniusVerificationRequired('Genius запрашивает проверку.')
                if response.status_code in (429,503):
                    try:delay=float(response.headers.get('Retry-After','30'))
                    except (TypeError,ValueError):
                        try:
                            deadline_date=parsedate_to_datetime(response.headers.get('Retry-After',''))
                            if deadline_date.tzinfo is None:deadline_date=deadline_date.replace(tzinfo=timezone.utc)
                            delay=(deadline_date-datetime.now(timezone.utc)).total_seconds()
                        except (TypeError,ValueError,OverflowError):delay=30
                    if not math.isfinite(delay):delay=30
                    delay=max(1,delay)
                    self.challenge = False
                    self.blocked_until=time.monotonic()+delay
                    raise GeniusBusy('Genius временно занят.')
                if response.status_code==403:
                    self.challenge = True
                    self.blocked_until=time.monotonic()+60
                    raise GeniusVerificationRequired('Genius ограничил доступ к странице.')
                if response.status_code == 404:
                    raise LyricsError('Страница Genius не найдена.')
                response.raise_for_status()
                data=bytearray()
                for chunk in response.iter_content(65536):
                    if cancelled():return ''
                    if time.monotonic()>deadline:raise LyricsError('Genius не ответил вовремя.')
                    data.extend(chunk)
                    if len(data)>3_000_000:raise LyricsError('Слишком большой ответ Genius.')
                body = data.decode('utf-8',errors='replace')
                if response.headers.get('cf-mitigated') == 'challenge' or (
                        'data-lyrics-container' not in body and
                        re.search(r'_cf_chl_opt|/cdn-cgi/challenge-platform/|<title>\s*(?:Just a moment|Attention Required|Captcha)', body, re.I)):
                    raise GeniusVerificationRequired('Genius запрашивает проверку.')
                return body
        except requests.RequestException:
            self.challenge = False
            self.blocked_until=max(self.blocked_until,time.monotonic()+15)
            raise LyricsError('Не удалось связаться с Genius.') from None
    def search_excerpt(self, phrase, *, cancelled):
        """Use lyric hits, not song-title similarity, for an unnamed upload."""
        if cancelled() or len(set(phrase.split())) < 5:
            return []
        try:
            data = json.loads(self.fetch('https://genius.com/api/search/lyric',
                                         {'q': phrase, 'per_page': 3}, cancelled))['response']
            hits = data.get('hits') or [hit for group in data.get('sections', [])
                                       if group.get('type') == 'lyric' for hit in group.get('hits', [])]
        except (ValueError, KeyError, TypeError, AttributeError):
            return []
        results = {}
        for hit in hits[:3]:
            if cancelled():
                break
            song = hit.get('result') or {}
            url = genius_url(song.get('url'))
            artist = (song.get('primary_artist') or {}).get('name')
            title = song.get('title')
            if not url or url in results or not artist or not title:
                continue
            record = self.page(url, artist, title, cancelled=cancelled, verify_artist=True)
            if record:
                record['duration'] = song.get('duration') or 0
                results[url] = record
        return list(results.values())

    def candidates(self,artist,title,*,cancelled=lambda:False):
        if cancelled():return []
        primary, featured = lyric_search_title(artist, title)
        try:
            query = ' '.join(filter(None, (artist, primary, featured)))
            data=json.loads(self.fetch('https://genius.com/api/search/song',{'q':query,'per_page':5},cancelled))
        except ValueError:
            raise LyricsError('Genius вернул неверный ответ.') from None
        response=data.get('response',{}) if isinstance(data,dict) else {}
        if not isinstance(response,dict):raise LyricsError('Genius вернул неверный ответ.')
        hits=response.get('hits',[])
        if not hits:
            sections=response.get('sections',[])
            hits=[hit for section in (sections if isinstance(sections,list) else []) if isinstance(section,dict) and section.get('type')=='song' for hit in (section.get('hits') or [])]
        if not isinstance(hits,list):raise LyricsError('Genius вернул неверный ответ.')
        candidates=[]
        for hit in hits[:10]:
            record=hit.get('result',{}) if isinstance(hit,dict) else {}
            if not isinstance(record,dict):continue
            name = record.get('title', '')
            artist_match, performer = genius_artist_score(artist, record)
            url=genius_url(record.get('url'))
            if not url or not isinstance(name,str) or not isinstance(performer,str):continue
            query_titles = genius_title_variants(title) + genius_title_variants(primary)
            similarity=max(SequenceMatcher(None, query, candidate).ratio()
                           for query in query_titles for candidate in genius_title_variants(name))
            if similarity<.72 or artist_match<.65:continue
            # Alternate live/remix/translation versions are not a match for the original.
            versions=LYRICS_VERSIONS
            if (set(normalized(name).split()) & versions)!=(set(normalized(primary).split()) & versions):continue
            candidates.append((similarity+artist_match,record,name,performer,url))
        return sorted(candidates,key=lambda x:x[0],reverse=True)[:2]

    def search(self,artist,title,duration=0,*,cancelled=lambda:False):
        results=[]
        for _,record,name,performer,url in self.candidates(artist,title,cancelled=cancelled):
            if cancelled():return []
            parser=GeniusHTML()
            try:parser.feed(self.fetch(url,cancelled=cancelled))
            except GeniusVerificationRequired as exc:
                if results:
                    return results
                exc.url = url
                raise
            except LyricsError:
                if time.monotonic()<self.blocked_until:raise
                continue
            text=parser.text()
            if text:
                results.append(dict(id='genius:'+str(record.get('id',url)),trackName=name,artistName=performer,
                                    duration=0,plainLyrics=text,source='Genius',sourceUrl=url))
        return results

    def page(self, url, artist, title, *, cancelled=lambda: False, verify_artist=False):
        if not (url := genius_url(url)) or cancelled():
            return None
        parser = GeniusHTML()
        parser.feed(self.fetch(url, cancelled=cancelled))
        text = parser.text()
        label = ' '.join(parser.title) or unquote(urlparse(url).path)
        credits = ' '.join(parser.credits)
        if text and genius_result_matches(label, credits, artist, title, direct=not verify_artist) and not cancelled():
            return dict(id='genius:'+url, artistName=artist, trackName=title, duration=0,
                        plainLyrics=text, source='Genius', sourceUrl=url)
        return None


class LyricsOvhProvider:
    def __init__(self):self.blocked_until=0
    def search(self,artist,title,duration=0,*,cancelled=lambda:False):
        if not artist.strip() or not title.strip() or cancelled():return []
        versions={'live','remix','cover','slowed','sped','translation','перевод','ремикс'}
        if set(normalized(title).split())&versions:return []
        if time.monotonic()<self.blocked_until:raise LyricsError('Lyrics.ovh временно недоступен.')
        url='https://api.lyrics.ovh/v1/'+quote(artist.strip(),safe='')+'/'+quote(title.strip(),safe='')
        try:
            with requests.get(url,stream=True,timeout=(3,6),headers={'User-Agent':'TwitchTune lyrics reader','Accept':'application/json'},allow_redirects=False) as response:
                if response.status_code==404:return []
                if response.status_code in (403,429,503):
                    try:delay=float(response.headers.get('Retry-After','30'))
                    except (ValueError,TypeError):delay=30
                    if not math.isfinite(delay):delay=30
                    self.blocked_until=time.monotonic()+max(1,delay)
                    raise LyricsError('Lyrics.ovh временно недоступен.')
                response.raise_for_status()
                body=bytearray();deadline=time.monotonic()+10
                for chunk in response.iter_content(65536):
                    if cancelled():return []
                    body.extend(chunk)
                    if len(body)>1_000_000 or time.monotonic()>deadline:raise LyricsError('Не удалось прочитать Lyrics.ovh.')
                data=json.loads(body.decode('utf-8'))
                text=plain_text({'plainLyrics':data.get('lyrics') if isinstance(data,dict) else ''})[:60_000]
                if not text or cancelled():return []
                return [dict(id='ovh:'+artist+':'+title,artistName=artist,trackName=title,duration=0,
                             plainLyrics=text,source='Lyrics.ovh',sourceUrl=url)]
        except (requests.RequestException,ValueError,UnicodeError):
            self.blocked_until=max(self.blocked_until,time.monotonic()+15)
            raise LyricsError('Не удалось связаться с Lyrics.ovh.') from None


class YandexLyricsProvider:
    def search(self,row,settings,*,cancelled=lambda:False):
        if row.get('source')!='Яндекс Музыка' or not settings.get('yandex_auth') or cancelled():return []
        from source_metadata import yandex_reference
        from yandex_direct import attach_session
        from yt_dlp import YoutubeDL
        from yt_dlp.networking import Request
        from yt_dlp_plugins.extractor.yandex_music_v2 import _api_headers
        try:
            ident,canonical=yandex_reference(row['url'])
            with YoutubeDL({'quiet':True,'no_warnings':True,'socket_timeout':7,'logger':Silent(),
                            **youtube_network_options(canonical)},auto_init=False) as ydl:
                attach_session(ydl,settings)
                def read(url):
                    if cancelled():return ''
                    with ydl.urlopen(Request(url,headers=_api_headers())) as response:
                        data=response.read(1_000_001)
                    if len(data)>1_000_000:raise LyricsError('Слишком большой ответ Яндекса.')
                    return data.decode('utf-8-sig',errors='replace')
                text=''
                try:
                    supplement=json.loads(read('https://api.music.yandex.ru/tracks/'+ident+'/supplement'))
                    supplement=supplement.get('result',supplement)
                    lyrics=supplement.get('lyrics') or {}
                    if lyrics.get('hasRights',True):text=lyrics.get('fullLyrics') or lyrics.get('lyrics') or ''
                except Exception:pass
                if not text and not cancelled():
                    # Lyrics signing protocol from the public yandex-music-api SDK.
                    # This is an application protocol key, never a user's credential.
                    stamp=int(time.time())
                    signature=base64.b64encode(hmac.new(b'p93jhgh689SBReK6ghtw62',f'{ident}{stamp}'.encode(),hashlib.sha256).digest()).decode()
                    params=urlencode({'format':'TEXT','timeStamp':stamp,'sign':signature})
                    data=json.loads(read(f'https://api.music.yandex.ru/tracks/{ident}/lyrics?{params}'))
                    data=data.get('result',data)
                    download=data.get('downloadUrl','')
                    parsed=urlparse(download)
                    host=parsed.hostname or ''
                    if parsed.scheme=='https' and not parsed.username and (host.endswith('.yandex.net') or host.endswith('.yandex.ru')):
                        text=read(download)
                text=plain_text({'plainLyrics':text})
                if not text or cancelled():return []
                artist,title=song_query(row)
                return [dict(id='yandex:'+ident,trackName=title or row['title'],artistName=artist,duration=row.get('duration') or 0,
                             plainLyrics=text[:60_000],source='Яндекс Музыка',sourceUrl=canonical)]
        except Exception:
            # No cookie details, signed URLs or raw account errors leave this source.
            raise LyricsError('Текст Яндекса недоступен для выбранного входа.') from None


def vk_lyrics_text(record):
    if not isinstance(record, dict):
        return ''
    value = record.get('text') or record.get('lyrics') or record.get('lines')
    if isinstance(value, dict):
        value = value.get('text') or value.get('lines')
    if isinstance(value, list):
        parts = []
        for line in value[:2000]:
            if isinstance(line, dict):
                line = line.get('text') or line.get('line')
            if isinstance(line, str):
                parts.append(line)
        value = '\n'.join(parts)
    return plain_text({'plainLyrics': value})[:60_000]


class VKLyricsProvider:
    def search(self, row, settings, *, cancelled=lambda: False):
        if row.get('source') != 'VK' or cancelled():
            return []
        from yt_dlp import YoutubeDL
        from vk_audio import TwitchTuneVKAudioIE, vk_audio_id, vk_audio_url
        from vk_records import AudioPage
        from vk_session import attach_vk_session
        from vk_web_api import web_audio_lyrics, web_audio_record

        source = vk_audio_url(row.get('url') or '')
        ident = vk_audio_id(source) if source else ''
        if not ident:
            return []
        try:
            with YoutubeDL({'quiet':True,'no_warnings':True,'socket_timeout':5,'logger':Silent(),
                            **youtube_network_options(source)}, auto_init=False) as ydl:
                extractor = TwitchTuneVKAudioIE(ydl, cancelled)
                attached = settings.get('vk_auth') and attach_vk_session(ydl, settings)
                if attached:
                    record = web_audio_record(extractor, source, ident)
                else:
                    page = AudioPage()
                    html = extractor._download_webpage(source, ident)
                    page.feed(html[:2_000_000])
                    record = next((item for item in page.records
                                   if f"{item['owner_id']}_{item['id']}" == ident), {})
                text = vk_lyrics_text(record)
                lyrics_id = str(record.get('lyrics_id') or record.get('lyricsId') or '')
                if not text and attached and re.fullmatch(r'[1-9]\d{0,15}', lyrics_id) and not cancelled():
                    text = vk_lyrics_text(web_audio_lyrics(extractor, ident, lyrics_id))
            if not text or cancelled():
                return []
            artist, title = song_query(row)
            return [dict(id='vk:'+ident, trackName=title, artistName=artist, duration=row.get('duration') or 0,
                         plainLyrics=text, source='VK Музыка', sourceUrl=source)]
        except Exception:
            raise LyricsError('VK Музыка не выдала текст этой записи.') from None
