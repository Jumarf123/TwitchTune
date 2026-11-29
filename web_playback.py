"""Prepare playable sources and restore the web player's profile-local state."""
from pathlib import Path
import threading

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtMultimedia import QMediaPlayer

from audio_normalization import AudioNormalizer, PlaybackAudio, source_stamp
from web_recovery import RecoveryJournal, review_draft


class WebPlayback:
    def __init__(self, main, directory):
        self.main = main
        self.directory = directory
        self.normalizer = AudioNormalizer(directory / 'normalized')
        self.preparing = None
        self.worker = None
        self.seek = None
        self.applying_seek = False
        self.restored = False
        self.error = ''
        self.journal = None
        self.drafts = {}
        self.last_checkpoint = None
        self.timer = QTimer(main)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.checkpoint)
        main.player.seekableChanged.connect(self.apply_seek)
        main.player.durationChanged.connect(self.apply_seek)
        main.player.mediaStatusChanged.connect(self.media_status)
        main.player.sourceChanged.connect(lambda _: QTimer.singleShot(0, self.checkpoint))
        main.player.playbackStateChanged.connect(self.playback_state)

    def enabled(self, key):
        return (self.main.cfg.get('web_preferences') or {}).get(key) is True

    def open_journal(self):
        if self.journal is None:
            self.journal = RecoveryJournal(self.directory / 'recovery.sqlite3')
        self.timer.start()

    @staticmethod
    def review_base(row):
        return [row['rating'], row['rating_details'], row['comment']]

    def restore(self):
        if not self.enabled('recovery'):
            return
        self.open_journal()
        for ident, saved in self.journal.drafts().items():
            row = self.main.store.get(ident)
            if row and saved.get('base') == self.review_base(row):
                self.drafts[ident] = review_draft(saved.get('value'))
            else:
                self.journal.write('draft/' + ident, None)
        saved = self.journal.playback()
        if saved:
            self.last_checkpoint = saved
            self.restore_playback(saved)
        if self.drafts:
            self.main.select_track(next(iter(self.drafts)))

    def restore_playback(self, saved):
        main = self.main
        row = main.store.get(saved.get('id'))
        track = main.store.get(saved.get('track'))
        try:
            stamp = source_stamp(track['path']) if track and track['path'] else None
        except OSError:
            stamp = None
        if (not row or row['status'] not in ('Готово', 'Играет') or stamp is None or
                list(stamp) != saved.get('source')):
            self.journal.write('playback', None)
            return
        position = max(0, int(saved.get('position', 0)))
        if row['source'] == 'Альбом' and track['album_id'] == row['album_id'] and track['album_position'] > 0:
            main.play_album_at(row['album_id'], track['album_position'] - 1, restore=position)
        elif row['id'] == track['id']:
            main.play_row(row, restore=position)
        else:
            self.journal.write('playback', None)

    def preferences_changed(self, previous):
        if self.enabled('recovery') != (previous.get('recovery') is True):
            if self.enabled('recovery'):
                self.open_journal()
                self.journal.clear()
                self.checkpoint()
            else:
                self.timer.stop()
                self.last_checkpoint = None
                self.drafts.clear()
                if self.journal:
                    self.journal.clear()
        if previous.get('normalization') is True and not self.enabled('normalization'):
            self.cancel()

    def remember_draft(self, ident, data):
        if not self.enabled('recovery'):
            return
        row = self.main.store.get(ident)
        if not row or row['album_position']:
            return
        draft = review_draft(data)
        self.journal.write('draft/' + ident, {'base': self.review_base(row), 'value': draft})
        self.drafts[ident] = draft

    def forget_draft(self, ident):
        if ident in self.drafts:
            self.journal.write('draft/' + ident, None)
            del self.drafts[ident]

    def checkpoint(self, position=None):
        main = self.main
        if not self.journal or not self.enabled('recovery') or main.closing or self.seek or self.applying_seek:
            return
        current = main.current
        if not current and self.preparing and self.preparing[3] is not None:
            return
        row = main.store.get(main.playing_track_id()) if current else None
        data = None
        if row and row['path'] and not main.player.source().isEmpty():
            try:
                stamp = list(source_stamp(row['path']))
                data = {'id': current, 'track': row['id'], 'source': stamp,
                        'position': main.player.position() if position is None else position}
            except OSError:
                pass
        if data != self.last_checkpoint:
            self.journal.write('playback', data)
            self.last_checkpoint = data

    def playback_state(self, state):
        if state == QMediaPlayer.PlayingState:
            self.restored = False
        elif state == QMediaPlayer.PausedState:
            self.checkpoint()

    def media_status(self, status):
        if status == QMediaPlayer.InvalidMedia and self.seek:
            self.seek = None
            self.error = 'Не удалось открыть сохранённую запись.'
            if self.journal and self.enabled('recovery'):
                self.journal.write('playback', None)
                self.last_checkpoint = None
        else:
            self.apply_seek()

    def apply_seek(self, *_):
        player = self.main.player
        if (self.seek and player.source() == self.seek[0] and player.isSeekable() and player.duration() > 0
                and player.mediaStatus() == QMediaPlayer.LoadedMedia):
            position = min(self.seek[1], max(0, player.duration() - 250))
            self.seek = None
            self.applying_seek = True
            try:
                player.pause()
                player.setPosition(position)
            finally:
                self.applying_seek = False
            self.restored = True
            self.checkpoint(position)

    def cancel(self):
        self.preparing = None
        if self.worker:
            self.worker.set()

    def open(self, row, start, restore):
        self.error = ''
        self.cancel()
        self.seek = None
        self.restored = False
        try:
            stamp = source_stamp(row['path'])
        except OSError:
            self.error = 'Аудиофайл больше недоступен.'
            return
        source = Path(stamp[0])
        if not self.enabled('normalization'):
            self.load(PlaybackAudio(source), start, restore)
            return
        target = self.normalizer.cached(stamp)
        if target:
            self.load(target, start, restore)
            return
        self.preparing = (row['id'], stamp, start, restore)
        if self.main.player.playbackState() == QMediaPlayer.PlayingState:
            self.main.player.pause()
        self.start_worker()

    def start_worker(self):
        if self.worker or not self.preparing:
            return
        request = self.preparing
        cancel = self.worker = threading.Event()
        keep = Path(self.main.player.source().toLocalFile())

        def done(audio=None, error=''):
            self.worker = None
            if self.preparing is request:
                self.preparing = None
                ident, stamp, start, restore = request
                row = self.main.store.get(ident)
                if not error and row and row['path']:
                    try:
                        if source_stamp(row['path']) == stamp:
                            self.load(audio, start, restore)
                    except OSError:
                        self.error = 'Аудиофайл больше недоступен.'
                elif error:
                    self.error = str(error)
                    self.main.log.appendPlainText(self.error)
            self.start_worker()

        self.main.run_async(lambda: self.normalizer.prepare(request[1], cancel.is_set, keep),
                            done, lambda error: done(error=error))

    def load(self, audio, start, restore):
        if restore is not None:
            self.seek = (QUrl.fromLocalFile(str(audio.path)), restore)
        start(audio, restore is None)
        if self.seek and self.main.player.source() != self.seek[0]:
            self.seek = None
        self.apply_seek()
        self.checkpoint()
