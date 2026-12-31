from pathlib import Path
from threading import Event
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

from codex_client import Codex, CodexError, MODEL
from lyrics_auto import auto_lookup, cached_match, description_candidate
from lyrics_web import direct_page as web_page
from lyrics_sources import GeniusProvider, GeniusVerificationRequired, GeniusBusy
from lyrics_rerura import ReruraProvider, ReruraVerificationRequired
from lyrics_resolver import LyricsResolver
from web_bridge import WebBridge

ROW = dict(artist='Artist', title='Song', id='one', duration=80, source='local')
RECORD = dict(artistName='Artist', trackName='Song', plainLyrics='Проверяем очень длинный текст из шести слов',
              source='Genius')
LINK = 'https://genius.com/Artist-song-lyrics'


class AutoTests(unittest.TestCase):
    def setUp(self):
        self.resolver = Mock()
        self.providers = [self.resolver.genius, self.resolver.rerura, self.resolver.lrclib, self.resolver.ovh]
        for provider in self.providers:
            provider.search.return_value = []
        web = patch('lyrics_auto.web_candidate', return_value=None)
        self.web = web.start()
        self.addCleanup(web.stop)
        codex = patch('lyrics_auto.Codex')
        self.client = codex.start().return_value
        self.addCleanup(codex.stop)

    def run_auto(self, row=ROW, audio=None, timeout=1):
        return auto_lookup(Path('.'), self.resolver, None, row, audio, Mock(), lambda:False, timeout=timeout)

    def test_first_sites_save_codex_calls(self):
        for provider in self.providers[:2]:
            provider.search.return_value = [RECORD]
            self.assertEqual(self.run_auto(audio=['fake'])['record'], RECORD)
            provider.search.return_value = []
        self.web.assert_not_called()
        self.resolver.lrclib.search.assert_not_called()
        self.client.connect.assert_not_called()

    def test_blocked_sites_are_skipped_not_fatal(self):
        self.resolver.genius.search.side_effect = GeniusVerificationRequired('captcha')
        self.resolver.rerura.search.side_effect = ReruraVerificationRequired('blocked')
        with patch('lyrics_auto.transcribe',return_value=dict(parts=[dict(text='ok')])):
            self.assertEqual(self.run_auto(audio=['fake'])['result']['effort'], 'medium')
        self.assertEqual(self.web.call_args.kwargs['blocked'], {'Genius', 'ReRuRa'})

    def test_hanging_site_does_not_hold_up_other_sources(self):
        started = time.monotonic()
        def slow(*args, cancelled, **kwargs):
            while not cancelled() and time.monotonic() - started < 5:
                time.sleep(.02)
        self.resolver.genius.search.side_effect = slow
        self.resolver.lrclib.search.return_value = [RECORD]
        self.assertEqual(self.run_auto(timeout=4)['record'], RECORD)
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(elapsed, 1.45)
        self.assertLess(elapsed, 3.5)

    def test_audio_prompt_always_includes_rights_without_a_ui_flag(self):
        for clips in (['track.wav'], ['first.wav', 'second.wav'], []):
            with self.subTest(clips=clips):
                client = Codex(Path('.'))
                client.temp = SimpleNamespace(name='temporary')
                client.call = Mock(side_effect=[dict(model=MODEL, thread=dict(id='thread')), dict(turn=dict(id='turn'))])
                client.send = Mock()
                client.cancelled = lambda: True
                with self.assertRaises(CodexError):
                    client.listen(clips, 'test', {})
                inputs = client.call.call_args.kwargs['input']
                self.assertEqual('права на текст' in inputs[0]['text'], bool(clips))
                self.assertEqual([item['path'] for item in inputs[1:]], clips)

    def test_codex_sends_interrupt_before_unsubscribe(self):
        client = Codex(Path('.'))
        client.temp = SimpleNamespace(name='temporary')
        client.call = Mock(side_effect=[dict(model=MODEL, thread=dict(id='thread')), dict(turn=dict(id='turn'))])
        client.send = Mock()
        client.cancelled = lambda:True
        with self.assertRaises(CodexError):
            client.listen([], 'test', {})
        self.assertEqual(client.call.call_args.kwargs['effort'], 'medium')
        sent = [c.args[0] for c in client.send.call_args_list]
        self.assertEqual([msg['method'] for msg in sent], ['turn/interrupt','thread/unsubscribe'])
        self.assertEqual(sent[0]['params'], dict(threadId='thread',turnId='turn'))

    def test_exact_record_interrupts_audio_and_web(self):
        listening, searching, cancelled, web_cancelled = Event(), Event(), Event(), Event()
        def search(*args, **kwargs):
            searching.set()
            while not args[-1]():
                time.sleep(.005)
            web_cancelled.set()
        def recognize(client, path, progress, stop):
            listening.set()
            end = time.monotonic() + 2
            while not stop() and time.monotonic() < end:
                time.sleep(.005)
            if stop():
                cancelled.set()
            raise CodexError('stopped')
        def ready(*args, **kwargs):
            if listening.wait(1) and searching.wait(1):
                return [RECORD]
        self.resolver.lrclib.search.side_effect = ready
        self.web.side_effect = search
        with patch('lyrics_auto.transcribe', side_effect=recognize):
            self.assertEqual(self.run_auto(audio=['fake'])['record'], RECORD)
        self.assertTrue(cancelled.wait(1))
        self.assertTrue(web_cancelled.wait(1))
        self.assertEqual(self.client.effort, 'medium')

    def test_unrelated_results_cannot_stop_audio(self):
        self.resolver.genius.search.return_value = [dict(RECORD, artistName='Other'), dict(RECORD, duration=92)]
        self.resolver.rerura.search.return_value = [dict(RECORD, needsVerification=True)]
        self.resolver.lrclib.search.return_value = [dict(RECORD, descriptionFallback=True)]
        with patch('lyrics_auto.transcribe', return_value={'parts':[{'text':'Из аудио'}]}):
            result = self.run_auto(audio=['fake'])
        self.assertEqual(result['result']['effort'], 'medium')
        self.assertEqual(result['result']['parts'][0]['text'], 'Из аудио')

    def test_repost_uses_title_credits_instead_of_soundcloud_uploader(self):
        row = dict(ROW, source='SoundCloud', track='idk  седьмоенебо. & sekairotten', artist='violence')
        self.resolver.lrclib.search.return_value = [dict(RECORD, trackName='idk',
                                                          artistName='седьмоенебо/sekairotten', duration=80)]
        with patch('lyrics_auto.description_candidate', return_value=None):
            self.assertIn('record', self.run_auto(row))
        self.assertEqual(self.resolver.genius.search.call_args.args[:2], ('седьмоенебо. & sekairotten', 'idk'))

    def test_wrong_credit_and_title_can_match_multiple_local_phrases(self):
        lines = 'Пять разных слов для примера и ещё один отдельный проверочный фрагмент'
        def search(*args, **kwargs):
            kwargs['unconfirmed'](dict(RECORD, plainLyrics=lines, sourceUrl='https://example.com/song'))
        self.web.side_effect = search
        for match, text in [(False, 'совсем другая песня с таким же названием'), (True, lines)]:
            data = auto_lookup('.', self.resolver, None, ROW, None, Mock(), lambda: False,
                               saved_transcript=dict(parts=[dict(text=text)]), timeout=1)
            self.assertEqual('record' in data, match)

    def test_unknown_filename_matches_preview_once(self):
        def listen(client, path, progress, stop):
            for _ in range(2):
                progress('test', [{'text': RECORD['plainLyrics']}])
            end = time.monotonic()+1
            while not stop() and time.monotonic()<end:
                time.sleep(.01)
            raise CodexError('cancelled')
        self.resolver.genius.search_excerpt.return_value = [RECORD]
        with patch('lyrics_auto.transcribe', side_effect=listen):
            self.assertEqual(self.run_auto(dict(ROW, artist='', title='1.mp3'), ['fake'])['record'], RECORD)
        self.resolver.genius.search_excerpt.assert_called_once()
        # A local excerpt hit can win before the parallel web worker gets scheduled.
        if self.web.called:
            self.assertEqual(self.web.call_args.kwargs['phrase'], RECORD['plainLyrics'].lower())

    def test_description_extracts_original_lines_only(self):
        row = dict(ROW, source='SoundCloud', url='https://soundcloud.com/fixture/song',
                   soundcloud_description='Контакты\nЭту строчку нужно сохранить\nИ вторую тоже\nhttps://example.com')
        for first, last, expected in [(2,3,True),(0,0,False),(1,4,False),(2,50,False)]:
            with patch('lyrics_auto.ask', return_value=dict(first=first,last=last)):
                candidate = description_candidate('.', None, row, lambda:False)
                self.assertEqual(bool(candidate), expected)
                if expected:
                    self.assertEqual(candidate['plainLyrics'], 'Эту строчку нужно сохранить\nИ вторую тоже')
        self.assertIsNone(cached_match(ROW, [dict(RECORD, source='SoundCloud')]))

    def test_external_link_is_allowlisted_and_has_matching_heading(self):
        fetch = self.resolver.rerura.fetch
        for url in ('https://localhost/lyrics', 'https://lirik.web.id@localhost/lyrics', 'http://lirik.web.id/test'):
            self.assertIsNone(web_page(self.resolver,url,'Artist','Song',lambda:False))
        fetch.assert_not_called()
        fetch.return_value = '<h1>Artist - Song</h1><div class="lyrics">First<br>Second</div><footer>noise</footer>'
        url = 'https://lirik.web.id/a/artist/song/'
        self.assertEqual(web_page(self.resolver,url,'Artist','Song',lambda:False)['plainLyrics'],'First\nSecond')
        self.assertIsNone(web_page(self.resolver,url,'Other','Song',lambda:False))

    def test_login_error_survives_timeout(self):
        self.web.side_effect = lambda *a, **k: time.sleep(.3)
        with patch('lyrics_auto.transcribe',side_effect=CodexError('Войди', 'login')):
            self.assertEqual(self.run_auto(audio=['fake'], timeout=.1)['action'], 'login')

    def test_stop_discards_late_result(self):
        bridge = SimpleNamespace(lyrics=dict(id='one',records=[]), transcript_job={}, transcript_stop=Event(),
                                 main=Mock(closing=False), close_verification=Mock(), publish=Mock(),
                                 use_lyrics=Mock(), next_lyrics_revision=lambda:5)
        bridge.main.store.get.return_value = ROW
        WebBridge.start_auto(bridge, ROW)
        done = bridge.main.run_async.call_args.args[1]
        WebBridge.lyrics_action(bridge, 'lyrics-transcribe-stop', 'one', {})
        done(dict(record=RECORD))
        self.assertTrue(bridge.transcript_stop.is_set())
        self.assertFalse(bridge.transcript_job)
        bridge.use_lyrics.assert_not_called()


class SessionTests(unittest.TestCase):
    def test_only_challenge_uses_browser(self):
        genius = GeniusProvider()
        genius.browser_fetch = Mock(return_value='verified')
        with patch.object(genius,'_http',side_effect=GeniusBusy('limit')):
            with self.assertRaises(GeniusBusy):
                genius.fetch(LINK)
        genius.browser_fetch.assert_not_called()
        with patch.object(genius,'_http',side_effect=GeniusVerificationRequired('blocked')):
            self.assertEqual(genius.fetch(LINK), 'verified')
        rerura = ReruraProvider()
        rerura.browser_fetch = Mock(return_value='verified')
        with patch.object(rerura,'_http',side_effect=ReruraVerificationRequired('blocked')):
            self.assertEqual(rerura.fetch('https://rerura.com/'), 'verified')
            with self.assertRaises(ReruraVerificationRequired):
                rerura.fetch('https://www.google.com/search',indexed=True)
        rerura.browser_fetch.assert_called_once()

    def test_close_clears_failed_scan_but_preserves_server_backoff(self):
        resolver = LyricsResolver(Mock())
        self.addCleanup(resolver.pool.shutdown)
        resolver.scans['song'] = (1,2,{})
        resolver.genius.blocked_until = 123
        resolver.session_changed('Genius')
        self.assertEqual(resolver.genius.blocked_until,123)
        self.assertFalse(resolver.scans)
        resolver.genius.challenge = True
        resolver.session_changed('Genius')
        self.assertEqual(resolver.genius.blocked_until,0)
