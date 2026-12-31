"""Find and read ReRuRa songs, leaving site verification to the user."""
import json
import re
import time
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit

import requests

from lyrics import LyricsError, lyric_search_title, normalized, plain_text

ROOT = 'https://rerura.com'
HOSTS = ('rerura.com', 'www.rerura.com')
LYRIC_FIELDS = {'lyrics', 'lyric', 'lyric-text', 'lyrics-text', 'song-text',
                'song-lyrics', 'songtext', 'lyrics-content', 'text-pesni'}
CHALLENGE = re.compile(r'click if you are human|нажмите, если вы человек|проверка браузера', re.I)


def rerura_host(url):
    try:
        parts = urlsplit(url)
        return (parts.scheme == 'https' and parts.hostname in HOSTS and not parts.username
                and not parts.password and parts.port in (None, 443))
    except (TypeError, ValueError):
        return False


def rerura_url(url):
    if not isinstance(url, str) or not rerura_host(url):
        return ''
    path = unquote(urlsplit(url).path).rstrip('/')
    if not re.fullmatch(r'/[a-z][a-z-]{1,24}/[^/\s?#\\]{1,300}-\d{1,12}', path):
        return ''
    return ROOT + quote(path, safe='/-._~')


def rerura_matches(label, artist, title):
    tokens = set(normalized(unquote(label).replace('-', ' ')).split())
    versions = {'live', 'remix', 'cover', 'translation', 'ремикс', 'перевод', 'кавер'}
    wanted_title = set(normalized(lyric_search_title(artist, title)[0]).split())
    wanted_artist = set(normalized(artist).split())
    return (bool(wanted_title) and wanted_title <= tokens and wanted_artist <= tokens
            and tokens & versions == (wanted_title | wanted_artist) & versions)


class ReruraHTML(HTMLParser):
    VOID = {'br', 'img', 'input', 'hr', 'meta', 'link', 'source', 'wbr'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.lyrics = []
        self.title = []
        self.links = []
        self.forms = []
        self.form = None
        self.structured = []
        self.script = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        parent = self.stack[-1] if self.stack else ('', False, False, False, False)
        field = ((attrs.get('id') or '') + ' ' + (attrs.get('class') or '')).lower()
        active = parent[1] or bool(set(field.split()) & LYRIC_FIELDS) or attrs.get('itemprop') == 'lyrics'
        heading = parent[2] or tag in ('h1', 'title')
        script = parent[3] or tag == 'script' and attrs.get('type') == 'application/ld+json'
        if script and tag == 'script':
            self.script = []
        skip = parent[4] or tag in ('script', 'style', 'button', 'svg', 'ins', 'nav')
        if tag == 'form':
            self.form = [attrs.get('action') or '/', (attrs.get('method') or 'get').lower(), '']
        if self.form and tag == 'input':
            name = attrs.get('name') or ''
            if attrs.get('type') == 'search' or name in ('q', 'query', 'search', 'text', 's'):
                self.form[2] = name
        if tag == 'a' and attrs.get('href') and len(self.links) < 500:
            self.links.append(attrs['href'])
        if tag == 'meta' and attrs.get('property') in ('og:title', 'twitter:title'):
            self.title.extend((' ', attrs.get('content') or '', ' '))
        if active and not skip and tag in ('br', 'div', 'p', 'pre'):
            self.lyrics.append('\n')
        if tag not in self.VOID:
            self.stack.append((tag, active, heading, script, skip))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == 'form' and self.form:
            if self.form[2] and self.form[1] == 'get':
                self.forms.append(self.form)
            self.form = None
        for index in range(len(self.stack) - 1, -1, -1):
            name, active, heading, script, skip = self.stack[index]
            if tag == name:
                if active and not skip and tag in ('div', 'p', 'pre'):
                    self.lyrics.append('\n')
                if heading and tag in ('h1', 'title'):
                    self.title.append(' ')
                if script and tag == 'script':
                    self.structured.append(''.join(self.script))
                del self.stack[index:]
                break

    def handle_data(self, data):
        if self.stack:
            _, active, heading, script, skip = self.stack[-1]
            if script:
                self.script.append(data)
            if not skip:
                if active:
                    self.lyrics.append(data)
                if heading:
                    self.title.append(data)

    def text(self):
        for chunk in self.structured:
            try:
                data = json.loads(chunk)
            except ValueError:
                continue
            pending = [data]
            for _ in range(100):
                if not pending:
                    break
                item = pending.pop()
                if isinstance(item, dict):
                    lyrics = item.get('lyrics')
                    if isinstance(lyrics, dict):
                        lyrics = lyrics.get('text') or lyrics.get('lyrics')
                    if isinstance(lyrics, str) and lyrics.strip():
                        return plain_text({'plainLyrics': lyrics})[:60_000]
                    pending.extend(item.values())
                elif isinstance(item, list):
                    pending.extend(item[:100])
        return re.sub(r'\n{3,}', '\n\n', plain_text({'plainLyrics': ''.join(self.lyrics)})).strip()[:60_000]


class ReruraVerificationRequired(LyricsError):
    pass


def rerura_record(url, html, artist, title):
    if CHALLENGE.search(html[:30_000]):
        raise ReruraVerificationRequired('ReRuRa просит подтвердить вход в окно сайта.')
    parser = ReruraHTML()
    parser.feed(html)
    if not rerura_matches(''.join(parser.title) or urlsplit(url).path, artist, title):
        return None
    text = parser.text()
    if text:
        return dict(id='rerura:' + url.rsplit('-', 1)[-1], artistName=artist, trackName=title,
                    duration=0, plainLyrics=text, source='ReRuRa', sourceUrl=url)
    return None


class ReruraProvider:
    def __init__(self):
        self.search_form = None
        self.form_expiry = 0.

    browser_fetch = None

    def fetch(self, url, params=None, *, cancelled=lambda: False, indexed=False):
        try:
            return self._http(url, params, cancelled, indexed)
        except ReruraVerificationRequired:
            if self.browser_fetch and not indexed and not cancelled() and rerura_host(url):
                body = self.browser_fetch('ReRuRa', url, params, cancelled)
                if body is not None:
                    return body
            raise

    @staticmethod
    def _http(url, params, cancelled, indexed):
        deadline = time.monotonic() + 7
        try:
            if cancelled():
                return ''
            with requests.get(url, params=params, timeout=(2.5, 4), stream=True, allow_redirects=False,
                              headers={'User-Agent': 'TwitchTune lyrics reader', 'Accept': 'text/html'}) as response:
                if response.status_code == 404:
                    return ''
                if not indexed and (response.status_code == 403 or response.headers.get('cf-mitigated') == 'challenge'):
                    raise ReruraVerificationRequired('ReRuRa запрашивает проверку.')
                if response.status_code != 200:
                    raise LyricsError('Поиск ReRuRa временно недоступен.')
                parts = bytearray()
                for chunk in response.iter_content(32_768):
                    if cancelled():
                        return ''
                    parts.extend(chunk)
                    if len(parts) > 1_500_000 or time.monotonic() >= deadline:
                        raise LyricsError('ReRuRa не ответил вовремя.')
                html = parts.decode('utf-8', errors='replace')
        except requests.RequestException:
            raise LyricsError('Не удалось связаться с ReRuRa.') from None
        if not indexed and CHALLENGE.search(html[:30_000]):
            raise ReruraVerificationRequired('ReRuRa просит подтвердить вход в окно сайта.')
        return html

    def page(self, url, artist, title, *, cancelled=lambda: False):
        url = rerura_url(url)
        if not url:
            return None
        html = self.fetch(url, cancelled=cancelled)
        return rerura_record(url, html, artist, title) if html else None

    def links(self, artist, title, *, cancelled=lambda: False):
        query = ' '.join((artist, title)).strip()
        if not query or cancelled():
            return []
        html = ''
        if time.monotonic() >= self.form_expiry:
            try:
                parser = ReruraHTML()
                parser.feed(self.fetch(ROOT + '/', cancelled=cancelled))
                self.search_form = next(((urljoin(ROOT, action), field) for action, _, field in parser.forms
                                         if rerura_host(urljoin(ROOT, action))), None)
            except ReruraVerificationRequired:
                raise
            except LyricsError:
                self.search_form = None
            self.form_expiry = time.monotonic() + (1800 if self.search_form else 60)
        if self.search_form:
            url, key = self.search_form
            html = self.fetch(url, {key: query}, cancelled=cancelled)
        if not html:
            html = self.fetch('https://www.google.com/search', {'q': 'site:rerura.com ' + query},
                              cancelled=cancelled, indexed=True)
        parser = ReruraHTML()
        parser.feed(html)
        links = {}
        for href in parser.links:
            href = unescape(href)
            if href.startswith('/url?'):
                params = parse_qs(urlsplit(href).query)
                href = (params.get('q') or params.get('url') or [''])[0]
            url = rerura_url(urljoin(ROOT, href) if self.search_form else href)
            if url and rerura_matches(urlsplit(url).path, artist, title):
                links[url] = None
        return list(links)[:2]

    def search(self, artist, title, duration=0, *, cancelled=lambda: False):
        results = []
        for url in self.links(artist, title, cancelled=cancelled):
            if cancelled():
                break
            try:
                result = self.page(url, artist, title, cancelled=cancelled)
            except ReruraVerificationRequired:
                result = dict(id='rerura:' + url.rsplit('-', 1)[-1], artistName=artist, trackName=title,
                              source='ReRuRa', sourceUrl=url, needsVerification=True)
            except LyricsError:
                continue
            if result:
                results.append(result)
        return results
