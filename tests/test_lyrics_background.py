from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core import QueueStore
from lyrics_background import BackgroundLyrics
from web_bridge import WebBridge, WebMain, lyrics_view


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = QueueStore(self.root / 'queue.sqlite3')
        self.addCleanup(self.store.db.close)
        self.tasks = []
        self.main = Mock(store=self.store, cfg={}, closing=False, smoke_test=False, lyrics_candidates=None)
        self.main.run_async.side_effect = lambda *args: self.tasks.append(args)
        self.main.incoming.emit.side_effect = lambda _, pair: pair[0](pair[1])
        self.main.playing_track_id.return_value = None
        self.bridge = SimpleNamespace(main=self.main, lyrics=None, lyrics_revision=0, transcript_job={},
                                      close_verification=Mock(), publish=Mock(), search_lyrics=Mock())
        for method in ('open_lyrics', 'next_lyrics_revision', 'remember_lyrics', 'background_finished',
                       'lyrics_action', 'visible_transcript_job'):
            setattr(self.bridge, method, getattr(WebBridge, method).__get__(self.bridge))
        self.bg = self.bridge.background = self.scheduler()
        self.record = dict(record=dict(source='Genius', artistName='Test', trackName='Song', plainLyrics='Строка'))

    def scheduler(self):
        return BackgroundLyrics(self.main, self.root, lyrics_view, self.bridge.background_finished)

    def add(self, n, lyrics=''):
        path = self.root / f'{n}.mp3'
        path.write_bytes(b'fixture')
        info = dict(id=f'{n:032x}', title='Song', artist='Test', duration=80, path=str(path), lyrics=lyrics)
        ident = self.store.add_local(info)
        if lyrics:
            with self.store.db:
                self.store.db.execute('UPDATE queue SET submitted_lyrics=? WHERE id=?', (lyrics, ident))
        return ident

    def test_batch_prioritizes_player_and_skips_cached_manual_submitted_and_history(self):
        a, b, c, d, e = (self.add(n) for n in range(5))
        f = self.add(5, 'Текст зрителя')
        self.store.update(d, manual_lyrics='Свой текст')
        self.store.update(e, status='Прослушано')
        self.main.playing_track_id.return_value = c
        self.bg.pump()
        self.bg.pump()
        self.assertEqual(list(self.bg.running), [c, a])
        self.assertEqual(self.bg.states, {a: 'searching', b: 'queued', c: 'searching', d: 'ready', f: 'ready'})
        self.assertEqual(len(self.tasks), 2)
        with patch('lyrics_background.auto_lookup', return_value=self.record) as auto:
            work, done, _ = self.tasks.pop(0)
            done(work())
            self.assertEqual(auto.call_args.args[3]['id'], c)
        self.bg.pump()
        self.assertEqual(list(self.bg.running), [a, b])
        self.tasks[0][1](self.record)
        self.tasks[1][1](dict(result=dict(parts=[dict(voice='1', text='Текст')], effort='medium')))
        self.tasks.clear()
        fresh = self.scheduler()
        fresh.pump()
        self.assertFalse(self.tasks)
        self.assertEqual(set(fresh.states.values()), {'ready'})

    def test_album_starts_as_tracks_finish_downloading(self):
        tracks = [dict(title=f'Song {n}', url=f'https://soundcloud.com/test/test-{n}') for n in range(2)]
        _, ids = self.store.add_album(dict(url='album', title='Album', source='SoundCloud', tracks=tracks), self.root)
        self.bg.pump()
        self.assertFalse(self.tasks)
        for i, ident in enumerate(ids, 1):
            path = self.root / f'album{i}.mp3'
            path.write_bytes(b'fixture')
            self.store.update(ident, status='Готово', path=str(path))
            self.bg.pump()
            self.assertEqual(len(self.tasks), i)
        self.assertEqual(list(self.bg.running), ids)

    def test_open_close_playback_do_not_cancel_or_duplicate_lookup(self):
        ident = self.add(1)
        self.main.lyrics_generation = 0
        WebMain.start_lyrics_lookup(self.main, self.store.get(ident))
        self.bg.pump()
        self.bridge.lyrics_action('lyrics-open', ident, {})
        self.bridge.lyrics_action('lyrics-auto', ident, {})
        self.assertTrue(self.bridge.visible_transcript_job()['background'])
        self.bridge.lyrics_action('lyrics-close', ident, dict(reading=dict(fontSize=18)))
        self.tasks[0][1](self.record)
        self.assertIsNone(self.bridge.lyrics)
        self.bridge.lyrics_action('lyrics-open', ident, {})
        self.assertEqual(self.bridge.lyrics['reading']['fontSize'], 18)
        self.assertEqual(self.bridge.lyrics['records'][0]['plainLyrics'], 'Строка')
        self.assertEqual(len(self.tasks), 1)
        self.bridge.search_lyrics.assert_not_called()

    def test_stop_remove_disable_and_late_results(self):
        a, b = self.add(1), self.add(2)
        self.bg.pump()
        self.bridge.lyrics_action('lyrics-transcribe-stop', a, {})
        self.store.delete(b)
        self.bg.pump()
        for work, done, _ in self.tasks:
            self.assertEqual(work(), {})
            done(self.record)
        self.assertFalse(self.store.read_lyrics_reader(a))
        self.assertEqual(self.bg.states, {a: 'stopped'})
        self.main.cfg['web_preferences'] = dict(autoLyrics=False)
        self.bg.pump()
        self.assertFalse(self.bg.states)
        self.main.cfg.clear()
        self.bg.pump()
        self.assertEqual(len(self.tasks), 3)
        self.main.cfg['web_preferences'] = dict(autoLyrics=False)
        self.bg.pump()
        self.tasks[2][1](self.record)
        self.assertFalse(self.store.read_lyrics_reader(a))

    def test_late_result_cannot_overwrite_replacement_or_manual_edit(self):
        a, b = self.add(1), self.add(2)
        self.bg.pump()
        self.store.update(a, manual_lyrics='Свой текст')
        Path(self.store.get(b)['path']).write_bytes(b'new recording')
        self.tasks[0][1](self.record)
        self.tasks[1][1](self.record)
        self.bg.pump()
        self.assertEqual(self.bg.states, {a: 'ready', b: 'searching'})
        self.assertFalse(self.store.read_lyrics_reader(a))
        self.assertFalse(self.store.read_lyrics_reader(b))
        self.assertEqual(len(self.tasks), 3)

    def test_failure_retains_login_prompt_no_retry_loop(self):
        ident = self.add(1)
        self.bg.pump()
        self.tasks[0][1](dict(error='Войди', action='login', sites={'Genius': 'https://genius.com'}))
        self.store.update(ident, status='Играет')
        self.bg.pump()
        self.bridge.lyrics_action('lyrics-open', ident, {})
        self.assertEqual(self.bridge.visible_transcript_job()['action'], 'login')
        self.assertIn('Genius', self.bridge.lyrics['verificationSites'])
        self.assertEqual(len(self.tasks), 1)

    def test_old_soundcloud_transcription_is_rechecked_once_without_audio(self):
        from lyrics_transcript import stamp
        ident = self.add(7)
        with self.store.db:
            self.store.db.execute("UPDATE queue SET source='SoundCloud' WHERE id=?", (ident,))
        saved = dict(parts=[dict(voice='1', text='Текст')])
        self.store.save_lyrics_reader(ident, dict(audioStamp=stamp(self.store.get(ident)), transcript=saved))
        self.bg.pump()
        work, done, _ = self.tasks.pop()
        with patch('lyrics_background.auto_lookup', return_value=self.record) as auto:
            done(work())
            self.assertIsNone(auto.call_args.args[4])
            self.assertEqual(auto.call_args.kwargs['saved_transcript'], saved)
        result = self.store.read_lyrics_reader(ident)
        self.assertEqual(result['transcript'], saved)
        self.assertEqual(result['preferred'], result['records'][0]['key'])
        self.scheduler().pump()
        self.assertFalse(self.tasks)
