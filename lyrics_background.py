"""Bounded background Auto jobs. State transitions and reader writes run on the GUI thread."""
from dataclasses import dataclass, field
import logging
import sqlite3
import threading

from lyrics import song_query
from lyrics_auto import auto_lookup, cached_match
from lyrics_transcript import empty_transcript, stamp


def saved_reader(store, row):
    state = store.read_lyrics_reader(row['id'])
    if state.get('autoAudio') and state['autoAudio'] != stamp(row):
        # The same queue slot may now hold a replacement recording.
        return {'reading': state.get('reading', {})}
    return state


def recheck(row, saved, audio):
    # Revisit old SoundCloud transcriptions once using their existing words.
    return (row.get('source') == 'SoundCloud' and saved.get('audioStamp') == audio
            and bool((saved.get('transcript') or {}).get('parts')) and not saved.get('checkedCredits'))


def ready(row, saved, audio):
    if row.get('manual_lyrics') or row.get('submitted_lyrics'):
        return True
    parts = (saved.get('transcript') or {}).get('parts')
    if parts and saved.get('audioStamp') == audio and not empty_transcript(parts) and not recheck(row, saved, audio):
        return True
    records = saved.get('records', [])
    if any(item.get('key') == saved.get('preferred') and item.get('plainLyrics')
           and not item.get('descriptionFallback') and not item.get('needsVerification') for item in records):
        return True
    return bool(cached_match(row, records))


def identity(row):
    return (row.get('path'), row.get('url'), row.get('replacement'), row.get('track') or row.get('title'),
            row.get('artist'), bool(row.get('manual_lyrics') or row.get('submitted_lyrics')))


@dataclass
class Lookup:
    audio: list
    stop: threading.Event = field(default_factory=threading.Event)
    message: str = 'Auto · Проверяем Genius и ReRuRa…'
    preview: list | None = None


class BackgroundLyrics:
    limit = 2

    def __init__(self, main, profile, view_records, on_complete):
        self.main = main
        self.profile = profile
        self.view_records = view_records
        self.on_complete = on_complete
        self.rows = {}
        self.states = {}
        self.running = {}
        self.failures = {}
        self.revision = None

    def enabled(self):
        return (not self.main.smoke_test and not self.main.closing
                and (self.main.cfg.get('web_preferences') or {}).get('autoLyrics', True) is not False)

    def stop(self, ident):
        job = self.running.pop(ident, None)
        if job:
            job.stop.set()
        if self.states.get(ident) in ('queued', 'searching', 'failed'):
            self.states[ident] = 'stopped'
        self.failures.pop(ident, None)

    def refresh(self):
        if not self.enabled():
            for ident in list(self.running):
                self.stop(ident)
            self.revision = None
            self.rows.clear()
            self.states.clear()
            self.failures.clear()
            return
        store = self.main.store
        with store.lock:
            if self.revision == store.db.total_changes:
                return
            active = store.rows('active')
            songs = {}
            for entry in active:
                tracks = store.album_tracks(entry['album_id']) if entry['source'] == 'Альбом' else [entry]
                for row in tracks:
                    if row.get('path') and row['status'] in ('Готово', 'Играет', 'Ждёт оценки'):
                        songs[row['id']] = row
            self.revision = store.db.total_changes
        for ident, old in self.rows.items():
            row = songs.get(ident)
            if not row or identity(row) != identity(old):
                self.stop(ident)
                self.states.pop(ident, None)
        self.rows = songs
        for ident, row in songs.items():
            if self.states.get(ident) in (None, 'stopped'):
                saved = saved_reader(store, row)
                if ready(row, saved, stamp(row)):
                    self.states[ident] = 'ready'
                else:
                    self.states.setdefault(ident, 'queued')

    def pump(self, opened=None):
        self.refresh()
        if not self.rows or len(self.running) >= self.limit:
            return
        for ident in dict.fromkeys((opened, self.main.playing_track_id(), *self.rows)):
            if self.states.get(ident) != 'queued':
                continue
            row = self.rows[ident]
            audio = stamp(row)
            if not audio:
                self.states[ident] = 'missing'
                continue
            saved = saved_reader(self.main.store, row)
            if ready(row, saved, audio):
                self.states[ident] = 'ready'
                continue
            self.start(row, audio, saved.get("transcript") if recheck(row, saved, audio) else None)
            if len(self.running) >= self.limit:
                break

    def start(self, row, audio, prior):
        ident = row['id']
        job = self.running[ident] = Lookup(audio)
        self.states[ident] = 'searching'

        def stopped():
            return job.stop.is_set() or self.main.closing

        def update(data):
            if self.running.get(ident) is job:
                job.message = 'Auto · ' + data[0]
                if data[1]:
                    job.preview = data[1]

        def progress(message, parts=None):
            if not stopped():
                self.main.incoming.emit('callback', (update, (message, parts)))

        def work():
            if stopped():
                return {}
            return auto_lookup(self.profile, self.main.lyrics_resolver, self.main.store,
                               row, None if prior else audio, progress, stopped, saved_transcript=prior)

        def finish(outcome):
            if stopped() or self.running.get(ident) is not job:
                return
            self.refresh()
            if stopped() or self.running.get(ident) is not job:
                return
            del self.running[ident]
            current = self.main.store.get(ident)
            if not current or stamp(current) != job.audio or identity(current) != identity(row):
                self.states.pop(ident, None)
                self.revision = None
                return
            try:
                state = saved_reader(self.main.store, current)
                if ready(current, state, job.audio):
                    self.states[ident] = 'ready'
                    return
                artist, title = song_query(current)
                if outcome.get('record'):
                    record = outcome['record']
                    artist, title = record.get('artistName') or artist, record.get('trackName') or title
                    item = self.view_records(current, [record], artist, title)[0]
                    previous = [r for r in state.get('records', []) if r['key'] != item['key']
                                and not r.get('needsVerification')]
                    state.update(records=[item, *previous], preferred=item['key'], artist=artist, title=title)
                elif outcome.get('result'):
                    state.update(transcript=outcome['result'], audioStamp=job.audio)
                elif not prior:
                    self.states[ident] = 'failed'
                    self.failures[ident] = outcome
                    return
                state['checkedCredits'] = True
                state['autoAudio'] = job.audio
                self.main.store.save_lyrics_reader(ident, state)
                self.states[ident] = 'ready'
            except (OSError, sqlite3.Error, ValueError, KeyError, IndexError):
                logging.warning('Не удалось сохранить результат Auto', exc_info=True)
                self.states[ident] = 'failed'
                self.failures[ident] = dict(error='Не удалось сохранить текст. Повтори Auto.')
            finally:
                self.on_complete(current)

        self.main.run_async(work, finish, lambda _: finish(dict(error='Поиск прервался. Повтори Auto.')))

    def visible_job(self, ident):
        state = self.states.get(ident)
        if state == 'failed':
            failure = self.failures[ident]
            return dict(id=ident, auto=True, background=True, action=failure.get('action'),
                        error=failure.get('error') or 'Auto не нашёл текст. Повтори поиск.')
        if state in ('queued', 'searching'):
            job = self.running.get(ident)
            return dict(id=ident, busy=True, auto=True, background=True,
                        message=job.message if job else 'Auto · Трек в очереди на поиск',
                        preview=job.preview if job else None)
        return None
