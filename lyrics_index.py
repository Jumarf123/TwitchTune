"""Find direct lyric pages through user-configured search APIs."""
from concurrent.futures import ThreadPoolExecutor
import re
from urllib.parse import unquote, urlsplit

import keyring
from keyring.errors import PasswordDeleteError
import requests

from lyrics import LYRICS_VERSIONS, LyricsError, lyric_search_title, normalized
from lyrics_rerura import rerura_matches, rerura_url
from lyrics_sources import genius_result_matches, genius_url


SERVICE = 'TwitchTune.LyricsSearch'
PROVIDERS = {'tavily': 'Tavily', 'serper': 'Serper'}
DOMAINS = {'Genius': 'genius.com', 'ReRuRa': 'rerura.com'}


def get_index_key(provider):
    try:
        return keyring.get_password(SERVICE, provider) or ''
    except Exception:
        return ''


def save_index_key(provider, key):
    if provider not in PROVIDERS:
        raise LyricsError('Неизвестный поисковый сервис.')
    key = key.strip()
    if key and not re.fullmatch(r'[A-Za-z0-9._-]{20,256}', key):
        raise LyricsError('Проверь ключ ' + PROVIDERS[provider] + '.')
    try:
        if key:
            keyring.set_password(SERVICE, provider, key)
        else:
            keyring.delete_password(SERVICE, provider)
    except PasswordDeleteError:
        if get_index_key(provider):
            raise LyricsError('Не удалось удалить ключ из хранилища Windows.') from None
    except Exception:
        raise LyricsError('Не удалось сохранить ключ в хранилище Windows.') from None
    return bool(key)


def directory_permalink(url, heading, snippet, artist, title):
    """Derive a provisional permalink only from an actual matching directory entry."""
    if not isinstance(url, str):
        return ''
    try:
        page = urlsplit(url)
        if page.scheme != 'https' or page.netloc not in ('genius.com', 'www.genius.com') or page.path != '/songs':
            return ''
    except ValueError:
        return ''
    if 'song directory' not in heading.casefold() or not artist.strip():
        return ''
    for entry in re.split(r'\s+·\s+|\s+\.{3}\s+', snippet):
        match = re.fullmatch(r'\s*(.+?)\s+[–—]\s+(.+?)\s+Lyrics\s*', entry, re.I)
        if not match or normalized(match[1]) != normalized(artist):
            continue
        if not genius_result_matches(match[2], match[1], artist, title):
            continue
        if match[1].isascii() and match[2].isascii():
            performer = '-'.join(re.findall(r'[A-Za-z0-9]+', match[1]))
            name = '-'.join(re.findall(r'[A-Za-z0-9]+', match[2])).lower()
            return genius_url(f'https://genius.com/{performer.capitalize()}-{name}-lyrics')
    return ''


def confirm_directory_links(key, candidates, artist, title, cancelled):
    """Read the public destination of old Genius permalinks and verify their current metadata."""
    if not key or cancelled():
        return []
    try:
        response = requests.post('https://api.tavily.com/extract', headers={'Authorization': 'Bearer ' + key},
                                 json={'urls': candidates, 'extract_depth': 'advanced', 'format': 'markdown'},
                                 allow_redirects=False, timeout=(2.5, 10))
        if response.status_code != 200:
            return []
        results = response.json().get('results', [])
        if not isinstance(results, list):
            return []
    except (requests.RequestException, ValueError, AttributeError):
        return []
    version = set(normalized(lyric_search_title(artist, title)[0]).split()) & LYRICS_VERSIONS
    links = []
    for item in results:
        if cancelled() or not isinstance(item, dict) or item.get('url') not in candidates:
            continue
        header = item.get('raw_content')
        if not isinstance(header, str):
            continue
        header = header[:8000]
        page_title = re.search(r'^# ([^\r\n]{1,280})\s*$', header, re.M)
        lyric_title = re.search(r'^## ([^\r\n]{1,280}) Lyrics\s*$', header, re.M | re.I)
        if not page_title or not lyric_title or normalized(page_title[1]) != normalized(lyric_title[1]):
            continue
        credits = header[:lyric_title.start()]
        if not set(normalized(artist).split()) <= set(normalized(credits).split()):
            continue
        if (set(normalized(page_title[1]).split()) & LYRICS_VERSIONS) != version:
            continue
        links.append({'source': 'Genius', 'url': item['url'], 'pageTitle': page_title[1].strip()})
    return links


def indexed_links(artist, title, *, source=None, cancelled=lambda: False):
    domains = [DOMAINS[source]] if source else list(DOMAINS.values())
    configured = [(provider, key) for provider in PROVIDERS if (key := get_index_key(provider))]
    if not configured or cancelled():
        return [], []

    primary, featured = lyric_search_title(artist, title)
    quoted_title = '"' + primary.replace('"', '') + '"'
    query = ' '.join(filter(None, (quoted_title, artist, featured)))
    full_name = title.split(' + ', 1)[0].strip()
    fallback_query = '"' + full_name.replace('"', '') + '"'

    def search(entry, query):
        provider, key = entry
        if provider == 'tavily':
            endpoint = 'https://api.tavily.com/search'
            headers = {'Authorization': 'Bearer ' + key}
            data = {'query': query[:400], 'include_domains': domains, 'search_depth': 'basic', 'max_results': 8}
            results_field, url_field, snippet_field = 'results', 'url', 'content'
        else:
            endpoint = 'https://google.serper.dev/search'
            headers = {'X-API-KEY': key}
            sites = ' OR '.join('site:' + domain for domain in domains)
            language = {'hl': 'ru', 'gl': 'ru'} if re.search('[А-Яа-яЁё]', query) else {'hl': 'en', 'gl': 'us'}
            data = {'q': f'({sites}) {query[:400]}', 'num': 8, **language}
            results_field, url_field, snippet_field = 'organic', 'link', 'snippet'
        label = PROVIDERS[provider]
        try:
            response = requests.post(endpoint, headers=headers, json=data, timeout=(2.5, 5), allow_redirects=False)
            if response.status_code in (401, 403):
                return [], [], f'{label} отклонил ключ.'
            if response.status_code in (402, 429, 432, 433):
                return [], [], f'{label} ограничил запросы.'
            if response.status_code != 200:
                return [], [], f'{label} временно недоступен.'
            results = response.json().get(results_field, [])
            if not isinstance(results, list):
                raise ValueError()
        except (requests.RequestException, ValueError, AttributeError):
            return [], [], f'{label} временно недоступен.'
        links, provisional = [], []
        for item in results[:10]:
            if cancelled():
                return [], [], ''
            if not isinstance(item, dict):
                continue
            raw = item.get(url_field)
            heading = str(item.get('title') or '')[:300]
            snippet = str(item.get(snippet_field) or '')[:1200]
            genius = genius_url(raw) if 'genius.com' in domains else ''
            rerura = rerura_url(raw) if 'rerura.com' in domains else ''
            if not (url := genius or rerura):
                if 'genius.com' in domains and (candidate := directory_permalink(raw, heading, snippet, artist, title)):
                    provisional.append(candidate)
                continue
            slug = unquote(urlsplit(url).path)
            credits = f'{heading} {slug} {snippet}'
            if genius and genius_result_matches(heading + ' ' + slug, credits, artist, title):
                links.append({'source': 'Genius', 'url': url})
            elif rerura and rerura_matches(heading + ' ' + slug, artist, primary):
                links.append({'source': 'ReRuRa', 'url': url})
        return links, provisional, ''

    def search_provider(entry):
        found, provisional, error = search(entry, query)
        if not (found or provisional or error) and primary != full_name and not cancelled():
            return search(entry, fallback_query)
        return found, provisional, error

    with ThreadPoolExecutor(max_workers=len(configured), thread_name_prefix='lyrics-index') as pool:
        output = list(pool.map(search_provider, configured))
    if cancelled():
        return [], []
    links = {match['url']: match for matches, _, _ in output for match in matches}
    issues = [error for _, _, error in output if error]
    if not any(match['source'] == 'Genius' for match in links.values()):
        candidates = list(dict.fromkeys(url for _, provisional, _ in output for url in provisional))[:2]
        if candidates:
            confirmed = confirm_directory_links(dict(configured).get('tavily'), candidates, artist, title, cancelled)
            links.update((choice['url'], choice) for choice in confirmed)
            if not confirmed and not cancelled():
                issues.append('Песня есть в каталоге Genius, но прямую страницу пока не удалось подтвердить.')
    return list(links.values())[:8], issues
