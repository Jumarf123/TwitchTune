"""Source fallback and shared bounded cache for automatic and manual lyrics lookup."""
import threading
import time
import json
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from lyrics import LyricsError,exact_match,normalized,song_query,plain_text
from lyrics_index import confirm_genius_links, get_index_key
from lyrics_rerura import ReruraProvider, ReruraVerificationRequired
from lyrics_sources import GeniusProvider, GeniusBusy, GeniusVerificationRequired, YandexLyricsProvider, LyricsOvhProvider, VKLyricsProvider, genius_result_matches


def combine_records(*groups):
    unique = {}
    for records in groups:
        for record in records:
            identity = (record.get('source') or 'LRCLIB', record.get('sourceUrl') or record.get('id') or
                        (record.get('artistName'), record.get('trackName'), record.get('plainLyrics')))
            previous = unique.get(identity)
            if not previous or previous.get('needsVerification') and plain_text(record):
                unique[identity] = record
    return list(unique.values())


class LyricsResolver:
    def __init__(self,lrclib,settings=lambda:{},store=None):
        self.lrclib=lrclib;self.settings=settings
        self.genius=GeniusProvider();self.yandex=YandexLyricsProvider();self.ovh=LyricsOvhProvider();self.store=store
        self.cache=OrderedDict();self.lock=threading.Lock()
        self.rerura=ReruraProvider();self.vk=VKLyricsProvider()
        self.source_lock=threading.Lock();self.scans=OrderedDict()
        self.pool=ThreadPoolExecutor(max_workers=8, thread_name_prefix='lyrics')

    def session_changed(self, site):
        with self.source_lock:
            self.scans.clear()
        if site == 'Genius' and self.genius.challenge:
            self.genius.blocked_until = 0
            self.genius.challenge = False
        elif site == 'ReRuRa':
            self.rerura.form_expiry = 0

    def search_page_links(self, artist, title, records=(), *, cancelled=lambda: False, on_blocked=None):
        links = {'Genius': [], 'ReRuRa': []}
        for record in records:
            source, url = record.get('source'), record.get('sourceUrl')
            if source in links and url and exact_match(record, artist, title):
                links[source].append(url)
        if cancelled():
            return []
        deadline = time.monotonic() + 8
        expired = lambda: cancelled() or time.monotonic() >= deadline
        providers = {
            'Genius': lambda: [url for _, _, name, performer, url in self.genius.candidates(artist, title, cancelled=expired)
                               if genius_result_matches(name, performer, artist, title)],
            'ReRuRa': lambda: self.rerura.links(artist, title, cancelled=expired),
        }
        pending = {self.pool.submit(search): source for source, search in providers.items() if not links[source]}
        while pending and not expired():
            completed, _ = wait(pending, timeout=max(0, min(.14, deadline - time.monotonic())),
                                return_when=FIRST_COMPLETED)
            for future in completed:
                source = pending.pop(future)
                try:
                    links[source] = future.result()
                except GeniusVerificationRequired:
                    if on_blocked:
                        on_blocked('')
                except LyricsError:
                    continue
        for future in pending:
            future.cancel()
        return [] if cancelled() else [url for urls in links.values() for url in urls[:2]]

    def confirm_page_links(self, choices, artist, title, *, cancelled=lambda: False, on_blocked=None):
        genius_urls = [item['url'] for item in choices if item['source'] == 'Genius']
        confirmed = {}
        if genius_urls:
            indexed_artists = {item['url'] for item in choices if item.get('indexedArtist')}
            confirmed = {item['url']: item for item in confirm_genius_links(
                get_index_key('tavily'), genius_urls, artist, title, cancelled, indexed_artists=indexed_artists)}

        def read(choice):
            if cancelled():
                return None
            try:
                if choice['source'] == 'Genius':
                    return self.genius.page(choice['url'], artist, title, verify_artist=True, cancelled=cancelled)
                return self.rerura.page(choice['url'], artist, title, cancelled=cancelled)
            except GeniusVerificationRequired:
                raise
            except LyricsError:
                return None

        pending = [(choice, self.pool.submit(read, choice)) for choice in choices if choice['url'] not in confirmed]
        for choice, future in pending:
            try:
                if future.result():
                    confirmed[choice['url']] = choice
            except GeniusVerificationRequired:
                if on_blocked and not cancelled():
                    on_blocked(choice['url'])
        return [] if cancelled() else [confirmed[item['url']] for item in choices if item['url'] in confirmed]

    def search_sources(self, artist, title, duration=0, *, row=None, force=False,
                       cancelled=lambda:False, progress=lambda _: None, on_blocked=None):
        row = row or {}
        artist, title = song_query({'artist': artist, 'track': title})
        if not title:
            raise LyricsError('Укажи название песни.')
        exact = tuple(map(normalized, (artist, title))) == tuple(map(normalized, song_query(row)))
        native = row.get('source') if exact and row.get('source') in ('VK', 'Яндекс Музыка') else ''
        context = row.get('url', '') if native or not artist else ''
        key = json.dumps(('sources-v1', context, normalized(artist), normalized(title), round(duration or 0)),
                         ensure_ascii=False)
        if cancelled():
            return []
        try:
            saved = self.store.lyrics_cache_read(key) if self.store else []
        except Exception:
            saved = []
        saved = [dict(record, cachedCopy=True) for record in saved if not record.get('needsVerification')]
        if saved:
            progress(saved)
            if not force:
                return saved
        with self.source_lock:
            scan = self.scans.get(key)
            if not scan or scan[0] < time.monotonic() or force and all(f.done() for f in scan[2]):
                deadline = time.monotonic() + 15
                expired = lambda: time.monotonic() >= deadline
                settings = self.settings()
                tasks = []
                if native == 'Яндекс Музыка':
                    tasks.append(('Яндекс Музыка', lambda: self.yandex.search(row, settings, cancelled=expired)))
                elif native == 'VK':
                    tasks.append(('VK Музыка', lambda: self.vk.search(row, settings, cancelled=expired)))
                tasks.extend([
                    ('ReRuRa', lambda: self.rerura.search(artist,title,duration,cancelled=expired)),
                    ('LRCLIB', lambda: self.lrclib.search(artist,title,duration,force=force,cancelled=expired)),
                    ('Genius', lambda: self.genius.search(artist,title,duration,cancelled=expired)),
                    ('Lyrics.ovh', lambda: self.ovh.search(artist,title,duration,cancelled=expired)),
                ])
                jobs = {self.pool.submit(run): (index, name) for index, (name, run) in enumerate(tasks)}
                scan = self.scans[key] = (deadline + 25, deadline, jobs)
                while len(self.scans) > 32:
                    self.scans.popitem(last=False)
            self.scans.move_to_end(key)
        _, deadline, jobs = scan
        pending = set(jobs)
        groups = {}
        failures = []
        results = saved
        while pending and not cancelled():
            completed, pending = wait(pending, timeout=max(0, min(.14, deadline-time.monotonic())),
                                      return_when=FIRST_COMPLETED)
            for future in completed:
                priority, name = jobs[future]
                try:
                    groups[priority] = future.result()
                except (GeniusVerificationRequired, ReruraVerificationRequired) as exc:
                    failures.append(name)
                    if on_blocked and not cancelled() and not isinstance(exc, GeniusBusy):
                        on_blocked(name, getattr(exc, 'url', ''))
                except Exception:
                    failures.append(name)
            if completed:
                results = combine_records(*(groups[i] for i in sorted(groups)), saved)
                if results and not cancelled():
                    progress(results)
            if time.monotonic() >= deadline:
                failures.extend(jobs[future][1] for future in pending)
                break
        if cancelled():
            return []
        if results and self.store and any(plain_text(record) and not record.get('cachedCopy') for record in results):
            try:
                self.store.lyrics_cache_write(key, [r for r in results if not r.get('needsVerification')])
            except Exception:
                pass
        if not results and failures:
            raise LyricsError('Текст не найден. Временно недоступны ' + ', '.join(dict.fromkeys(failures)) + '.')
        return results
    def search(self,artist,title,duration=0,*,row=None,force=False,cancelled=lambda:False):
        if not title.strip():raise LyricsError('Укажи название песни.')
        row=row or {}
        artist,title=song_query({'artist':artist,'track':title})
        if not title:raise LyricsError('Укажи название песни.')
        key=(row.get('url','') if not artist else '',normalized(artist),normalized(title),round(duration or 0))
        if cancelled():return []
        try:saved=self.store.lyrics_cache_read(json.dumps(key,ensure_ascii=False)) if self.store else []
        except Exception:saved=[]
        if saved and not force:return [dict(record,cachedCopy=True) for record in saved]
        while not self.lock.acquire(timeout=.1):
            if cancelled():return []
        try:
            if cancelled():return []
            cached=self.cache.get(key)
            if not force and cached and cached[0]>time.monotonic():
                self.cache.move_to_end(key)
                if cached[2]:raise LyricsError(cached[2])
                return cached[1]
            errors=[];candidates=[]
            query_matches=tuple(map(normalized,(artist,title)))==tuple(map(normalized,song_query(row)))
            if row.get('source')=='Яндекс Музыка' and query_matches:
                try:
                    result=self.yandex.search(row,self.settings(),cancelled=cancelled)
                    if cancelled():return []
                    if result:return self.remember(key,result)
                except Exception:errors.append('Яндекс Музыка недоступен')
            if cancelled():return []
            try:
                candidates=self.lrclib.search(artist,title,duration,force=force,cancelled=cancelled)
                if cancelled():return []
                if any(plain_text(x) and (exact_match(x,artist,title,duration) or (not artist and normalized(x['trackName'])==normalized(title))) for x in candidates):
                    return self.remember(key,candidates)
            except Exception:errors.append('LRCLIB недоступен')
            if cancelled():return []
            try:
                result=self.ovh.search(artist,title,duration,cancelled=cancelled)
                if cancelled():return []
                if result:return self.remember(key,result+candidates)
            except Exception:errors.append('Lyrics.ovh недоступен')
            if cancelled():return []
            try:
                result=self.genius.search(artist,title,duration,cancelled=cancelled)
                if cancelled():return []
                if result:
                    return self.remember(key,result+candidates)
            except Exception:errors.append('Genius недоступен')
            if cancelled():return []
            if any(plain_text(record) for record in candidates):return self.remember(key,candidates)
            if saved:return [dict(record,cachedCopy=True) for record in saved]
            if candidates:return self.remember(key,candidates)
            message='Текст не найден в доступных источниках. Недоступны: '+', '.join(errors)+'. Попробуй позже или уточни название.' if errors else ''
            self.remember(key,[],message)
            if message:raise LyricsError(message)
            return []
        finally:self.lock.release()
    def remember(self,key,results,error=''):
        if self.store and any(plain_text(record) for record in results):
            try:self.store.lyrics_cache_write(json.dumps(key,ensure_ascii=False),results)
            except Exception:pass
        self.cache[key]=(time.monotonic()+(28800 if results else 30),results,error)
        self.cache.move_to_end(key)
        while len(self.cache)>100:self.cache.popitem(last=False)
        return results
