"""Find direct lyric pages through user-configured search APIs."""
from concurrent.futures import ThreadPoolExecutor
import re
from urllib.parse import unquote, urlsplit

import keyring
from keyring.errors import PasswordDeleteError
import requests

from lyrics import LyricsError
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


def indexed_links(artist, title, *, source=None, cancelled=lambda: False):
    domains = [DOMAINS[source]] if source else list(DOMAINS.values())
    configured = [(provider, key) for provider in PROVIDERS if (key := get_index_key(provider))]
    if not configured or cancelled():
        return [], []

    def search(entry):
        provider, key = entry
        primary, *featured = title.split(' + ')
        query = ' '.join(filter(None, (f'"{primary.strip()}"', artist, *featured)))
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
                return [], f'{label} отклонил ключ.'
            if response.status_code in (402, 429, 432, 433):
                return [], f'{label} ограничил запросы.'
            if response.status_code != 200:
                return [], f'{label} временно недоступен.'
            results = response.json().get(results_field, [])
            if not isinstance(results, list):
                raise ValueError()
        except (requests.RequestException, ValueError, AttributeError):
            return [], f'{label} временно недоступен.'
        links = []
        for item in results[:10]:
            if cancelled():
                return [], ''
            if not isinstance(item, dict):
                continue
            raw = item.get(url_field)
            genius = genius_url(raw) if 'genius.com' in domains else ''
            rerura = rerura_url(raw) if 'rerura.com' in domains else ''
            if not (url := genius or rerura):
                continue
            heading = str(item.get('title') or '')[:300]
            slug = unquote(urlsplit(url).path)
            credits = f'{heading} {slug} {str(item.get(snippet_field) or "")[:800]}'
            if genius and genius_result_matches(heading + ' ' + slug, credits, artist, title):
                links.append(url)
            elif rerura and rerura_matches(heading + ' ' + slug, artist, title):
                links.append(url)
        return links, ''

    with ThreadPoolExecutor(max_workers=len(configured), thread_name_prefix='lyrics-index') as pool:
        output = list(pool.map(search, configured))
    if cancelled():
        return [], []
    links = list(dict.fromkeys(url for matches, _ in output for url in matches))[:8]
    return links, [error for _, error in output if error]
