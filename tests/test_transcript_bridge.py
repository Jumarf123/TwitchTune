"""Exercise the same callback order as the desktop command bridge."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from codex_client import CodexError
from lyrics_transcript import stamp
from web_bridge import WebBridge


class TranscriptBridgeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'song.mp3'
        path.write_bytes(b'fixture')
        self.row = dict(id='test', title='Song', artist='Artist', duration=85, path=str(path))
        self.tasks = []
        main = Mock(closing=False)
        main.run_async.side_effect = lambda *args: self.tasks.append(args)
        main.store.get.return_value = self.row
        main.store.read_lyrics_reader.return_value = {}
        main.incoming.emit.side_effect = lambda _, pair: pair[0](pair[1])
        main.lyrics_resolver.search_sources.return_value = [
            dict(trackName='Song', artistName='Artist', duration=85, plainLyrics='Строка', source='Genius')]
        self.bridge = SimpleNamespace(main=main, transcript_stop=Event(), transcript_job={}, codex=Mock(),
            lyrics=dict(id='test', records=[]), publish=Mock(), remember_lyrics=Mock(), notify=Mock())
        for method in ('use_online_lyrics', '_apply_transcript_online', 'start_transcript'):
            setattr(self.bridge, method, getattr(WebBridge, method).__get__(self.bridge))
        web = patch('web_bridge.web_candidate',return_value=None)
        web.start()
        self.addCleanup(web.stop)
        timer = patch('web_bridge.QTimer')
        timer.start()
        self.addCleanup(timer.stop)

    def start(self):
        self.bridge.start_transcript(self.row, 'start', None, None, 'low')
        return self.tasks.pop(0), self.tasks.pop(0)

    def test_refusal_before_or_after_lookup(self):
        for early in (True, False):
            with self.subTest(early=early), patch('web_bridge.transcribe', side_effect=CodexError('Отказ','refusal')):
                self.bridge.lyrics = dict(id='test', records=[])
                online, speech = self.start()
                for work, done, _ in ([online,speech] if early else [speech,online]):
                    done(work())
                self.assertEqual(self.bridge.lyrics['records'][0]['plainLyrics'], 'Строка')
                self.assertEqual(self.bridge.transcript_job['online']['used'], self.bridge.lyrics['preferred'])
                self.assertFalse(self.bridge.transcript_job.get('busy'))

    def test_cancel_and_restart_cannot_publish_stale_result(self):
        online, speech = self.start()
        self.bridge.transcript_stop.set()
        speech[1](dict(error='Cancelled'))
        self.start()
        online[1](online[0]())
        self.assertTrue(self.bridge.transcript_job['online']['searching'])
        self.assertTrue(self.bridge.transcript_job['busy'])

    def test_empty_result_preserves_existing_text(self):
        self.bridge.lyrics.update(transcript=dict(parts=[dict(text='Старый текст')]), audioStamp=stamp(self.row))
        online, speech = self.start()
        online[1](None)
        speech[1](dict(error='Нет слов', action='empty'))
        self.assertEqual(self.bridge.lyrics['transcript']['parts'][0]['text'], 'Старый текст')
        self.assertFalse(self.bridge.transcript_job.get('busy'))
        self.bridge.main.store.save_lyrics_reader.assert_not_called()

    def test_content_search_starts_on_preview_once(self):
        self.row.update(title='1', artist='')
        self.bridge.start_transcript(self.row, 'start', None, None, 'low')
        self.assertEqual(len(self.tasks), 1)
        preview = [dict(text='Здесь живет один очень тихий кот')]
        def recognize(client, path, progress, *args):
            progress('Слушаем', preview)
            progress('Проверяем', preview)
            return dict(parts=preview)
        with patch('web_bridge.transcribe', side_effect=recognize):
            run, done, _ = self.tasks.pop()
            result = run()
            self.assertEqual(len(self.tasks), 1)
            done(result)
            self.assertEqual(len(self.tasks), 1)
            lookup, found, _ = self.tasks.pop()
            self.bridge.main.lyrics_resolver.genius.search_excerpt.return_value = [
                dict(trackName='Song',artistName='Artist',plainLyrics=preview[0]['text'],duration=12)]
            found(lookup())
            self.assertNotIn('found', self.bridge.transcript_job['online'])
