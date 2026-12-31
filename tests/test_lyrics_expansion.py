import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

from lyrics import LyricsError
from core import QueueStore
from lyrics_gemini import MODELS, find_lyrics_links, lyric_link, search_lyrics_links
from lyrics_index import indexed_links
from lyrics_rerura import ReruraProvider, ReruraVerificationRequired, rerura_record
from lyrics_resolver import LyricsResolver
from lyrics_sources import VKLyricsProvider
from web_bridge import WebBridge
from web_verification import GeniusVerification


RERURA = 'https://rerura.com/russian/test-artist-test-song-123'
GENIUS = 'https://genius.com/Test-artist-test-song-lyrics'
ALMOST_DAWN = 'https://genius.com/Extrasensory-almost-dawn-lyrics'
SOUNDCLOUD_TITLE = 'почти рассвет + animegirl88 + athysue'


class LyricsExpansionTests(unittest.TestCase):
    def test_normal_search_prompts_once_for_challenge_even_on_song_page(self):
        for status, body, site, expected in [
            (403, '', 'Genius', True), (200, '<title>Just a moment</title>', 'Genius', True),
            (503, '', 'Genius', False), (429, '', 'Genius', False), (403, '', 'ReRuRa', True),
        ]:
            with self.subTest(status=status, site=site):
                resolver = LyricsResolver(Mock(search=Mock(return_value=[])))
                self.addCleanup(resolver.pool.shutdown)
                resolver.ovh.search = Mock(return_value=[])
                if site == 'Genius':
                    resolver.rerura.search = Mock(return_value=[])
                    resolver.genius.candidates = Mock(return_value=[(2, {}, 'Song', 'Artist', GENIUS)])
                else:
                    resolver.genius.search = Mock(return_value=[])
                reply = Mock(status_code=status, headers={}, iter_content=lambda _: [body.encode()])
                def run(work, done, failed):
                    try:
                        result = work()
                    except LyricsError as exc:
                        failed(str(exc))
                    else:
                        done(result)
                main = SimpleNamespace(closing=False, incoming=Mock(), lyrics_resolver=resolver, run_async=run)
                bridge = SimpleNamespace(main=main, next_lyrics_revision=lambda: 1, publish=Mock(),
                    verification=None, transcript_job={}, verify_lyrics=Mock(), remember_lyrics=Mock(),
                    lyrics=dict(id=42, artist='Artist', title='Song', records=[]))
                with patch('requests.get') as req:
                    req.return_value.__enter__.return_value = reply
                    WebBridge.search_lyrics(bridge, {'id':42}, 'Artist', 'Song', False)
                self.assertEqual(bridge.verify_lyrics.call_count, int(expected))
                if expected:
                    data = bridge.verify_lyrics.call_args.args[1]
                    self.assertEqual((data['artist'], data['source']), ('Artist', site))
                    self.assertEqual(data['url'], GENIUS if site == 'Genius' else '')
                    self.assertTrue(data['exact'])
                    self.assertIn(site, bridge.lyrics['verificationSites'])
                    self.assertFalse(bridge.lyrics['error'])
                else:
                    self.assertTrue(bridge.lyrics['error'])

    def test_unnamed_import_uses_lyrics_search_and_ordered_words(self):
        from web_bridge import generic_track_name, transcript_search_phrase, content_match
        row = dict(title='1.mp3', path='tracks/0ac94caeb8594d6993c16ee05e79b174.mp3')
        self.assertTrue(generic_track_name(row))
        self.assertFalse(generic_track_name(dict(row, title='Настоящее название')))
        phrase = transcript_search_phrase(dict(parts=[dict(text='Здесь живёт[[поёт]] один очень тихий кот')]))
        self.assertEqual(phrase, 'здесь живёт один очень тихий кот')
        self.assertFalse(content_match(dict(plainLyrics='кот тихий очень один живет здесь'), phrase))
        resolver = LyricsResolver(Mock())
        self.addCleanup(resolver.pool.shutdown)
        provider = resolver.genius
        payload = dict(response=dict(hits=[dict(result=dict(title='Song', primary_artist=dict(name='Artist'), url=GENIUS))]))
        html = ('<meta property="og:title" content="Artist – Song Lyrics"><div data-lyrics-container="true">'
                'Здесь живет один очень тихий кот</div><footer>Реклама</footer>')
        with patch.object(provider, 'fetch', side_effect=[json.dumps(payload), html]) as fetch:
            matches = provider.search_excerpt(phrase, cancelled=lambda:False)
        self.assertTrue(fetch.call_args_list[0].args[0].endswith('/search/lyric'))
        self.assertTrue(content_match(matches[0], phrase))
        self.assertNotIn('Реклама', matches[0]['plainLyrics'])

    def test_ai_opens_genius_interactively_only_when_http_confirmation_is_blocked(self):
        for status, body, link in [
                (403, '', GENIUS), (429, '', GENIUS), (503, '', GENIUS),
                (200, '<title>Just a moment...</title>', GENIUS), (403, '', '')]:
            with self.subTest(status=status, link=link):
                resolver = LyricsResolver(Mock())
                self.addCleanup(resolver.pool.shutdown)
                resolver.rerura.links = Mock(return_value=[])
                response = Mock(status_code=status, headers={}, iter_content=lambda _: [body.encode()])
                response.__enter__ = Mock(return_value=response)
                response.__exit__ = Mock(return_value=False)
                main = SimpleNamespace(closing=False, incoming=Mock(), lyrics_resolver=resolver,
                                       run_async=lambda work, done, failed: done(work()))
                bridge = SimpleNamespace(main=main, next_lyrics_revision=lambda: 1, publish=Mock(),
                    lyrics={'id': 42, 'artist': 'Test Artist', 'title': 'Test Song'},
                    verify_lyrics=Mock(), remember_lyrics=Mock())
                bridge.load_ai_lyrics = MethodType(WebBridge.load_ai_lyrics, bridge)
                def web_search(*args, candidates, **kwargs):
                    if link:
                        candidates.append(lyric_link(link))
                with patch('web_bridge.web_candidate', side_effect=web_search), \
                        patch('lyrics_resolver.get_index_key', return_value=''), \
                        patch('lyrics_sources.requests.get', return_value=response):
                    WebBridge.search_ai_lyrics(bridge, {'id': 42}, {})
                bridge.verify_lyrics.assert_called_once_with({'id': 42}, {
                    'source': 'Genius', 'artist': 'Test Artist', 'title': 'Test Song',
                    'url': link, 'exact': True, 'needsVerification': True})
                self.assertFalse(bridge.lyrics['ai']['verified'])
                self.assertFalse(bridge.lyrics['ai']['error'])

    def test_indexes_find_direct_genius_page_with_translated_title_and_featured_artists(self):
        title = 'экстрасенсорика (extrasensory) – почти рассвет (Almost Dawn) Lyrics'

        def reply(url, *, json, headers, timeout, allow_redirects):
            self.assertFalse(allow_redirects)
            if 'tavily' in url:
                self.assertEqual(json['include_domains'], ['genius.com'])
                self.assertIn('"почти рассвет"', json['query'])
                return Mock(status_code=200, json=Mock(return_value={'results': [
                    {'title': title, 'url': ALMOST_DAWN + '/q/writer'},
                    {'title': title, 'url': ALMOST_DAWN + '?ref=search'},
                ]}))
            self.assertIn('site:genius.com', json['q'])
            return Mock(status_code=200, json=Mock(return_value={'organic': [
                {'title': title, 'link': ALMOST_DAWN},
                {'title': title + ' remix', 'link': 'https://genius.com/Extrasensory-almost-dawn-remix-lyrics'},
            ]}))

        with patch('lyrics_index.get_index_key', return_value='test-key'), \
                patch('lyrics_index.requests.post', side_effect=reply):
            links, issues = indexed_links('экстрасенсорика', SOUNDCLOUD_TITLE, source='Genius')
        self.assertEqual(links, [dict(lyric_link(ALMOST_DAWN), indexedArtist=True)])
        self.assertEqual(issues, [])

    def test_indexes_follow_an_old_genius_permalink_when_the_track_was_renamed(self):
        title = 'Pop music sekairotten and kwae13 2026'
        old_url = 'https://genius.com/Sekairotten-pop-music-sekairotten-and-kwae13-2026-lyrics'
        current_title = 'внутри меня так пусто (IMSE)'

        def reply(url, *, json, **options):
            if url.endswith('/extract'):
                self.assertEqual(json['urls'], [old_url])
                markdown = f'Text extracted.\n## {current_title} Lyrics\nТекст'
                return Mock(status_code=200, json=Mock(return_value={'results': [
                    {'url': old_url, 'raw_content': markdown},
                ]}))
            self.assertIn('"Pop music" sekairotten kwae13', json['query'])
            return Mock(status_code=200, json=Mock(return_value={'results': [{
                'title': 'Song Directory | Genius',
                'url': 'https://genius.com/songs?last_id=100',
                'content': f'Someone – Other Song Lyrics · sekairotten – {title} Lyrics · Another – Song Lyrics',
            }]}))

        with patch('lyrics_index.get_index_key', side_effect=lambda name: 'test-key' if name == 'tavily' else ''), \
                patch('lyrics_index.requests.post', side_effect=reply):
            choices, _ = search_lyrics_links('gemini-key', 'sekairotten', title, Mock(),
                                            indexed=lambda: indexed_links('sekairotten', title), confirm=Mock())
        self.assertEqual(choices, [{'source': 'Genius', 'url': old_url, 'pageTitle': current_title}])
        new_url = 'https://genius.com/Sekairotten-co-lyrics'
        window = SimpleNamespace(expected=('sekairotten', choices[0]['pageTitle']), target=old_url,
                                 closed=False, reading=True, finish_read=Mock())
        GeniusVerification.finish_genius(window, new_url, json.dumps({
            'title': current_title + ' Lyrics', 'credits': 'sekairotten', 'text': 'Текст',
        }))
        window.finish_read.assert_called_once_with(new_url, 'Текст')

    def test_grounded_gemini_links_are_filtered_by_independent_confirmation(self):
        correct = lyric_link(GENIUS)
        wrong = lyric_link('https://genius.com/Another-artist-test-song-lyrics')
        with patch('lyrics_gemini.find_lyrics_links', return_value=[wrong, correct]):
            confirm = Mock(return_value=[correct])
            choices, _ = search_lyrics_links('gemini-key', 'Test Artist', 'Test Song', Mock(), confirm=confirm)
            self.assertEqual(choices, [correct])
            confirm.assert_called_once_with([wrong, correct])
            choices, notice = search_lyrics_links('gemini-key', 'Test Artist', 'Test Song', lambda: [],
                                                 confirm=lambda _: [])
        self.assertEqual(choices, [])
        self.assertIn('не нашёл ссылок', notice)

    def test_same_title_by_another_artist_does_not_confirm_a_gemini_link(self):
        resolver = LyricsResolver(Mock())
        self.addCleanup(resolver.pool.shutdown)
        resolver.genius = Mock(page=Mock(return_value=None))
        choice = lyric_link('https://genius.com/Another-artist-test-song-lyrics')
        markdown = 'Cover art by Another Artist\n# Test Song\n## Test Song Lyrics\nСтрока'
        response = Mock(status_code=200, json=Mock(return_value={'results': [
            {'url': choice['url'], 'raw_content': markdown},
        ]}))
        with patch('lyrics_resolver.get_index_key', return_value='test-key'), \
                patch('lyrics_index.requests.post', return_value=response):
            self.assertEqual(resolver.confirm_page_links([choice], 'Test Artist', 'Test Song'), [])
        self.assertTrue(resolver.genius.page.call_args.kwargs['verify_artist'])
        excerpt = {'url': GENIUS, 'raw_content': 'Title: Genius Lyrics\r\n## Test Song Lyrics\r\nСтрока'}
        response.json.return_value = {'results': [excerpt]}
        choice = lyric_link(GENIUS)
        with patch('lyrics_resolver.get_index_key', return_value='test-key'), \
                patch('lyrics_index.requests.post', return_value=response):
            self.assertEqual(resolver.confirm_page_links([choice], 'Test Artist', 'Test Song'), [])
            self.assertEqual(resolver.confirm_page_links([dict(choice, indexedArtist=True)], 'Test Artist', 'Test Song'),
                             [dict(choice, pageTitle='Test Song')])

    def test_genius_import_accepts_direct_page_with_credits_in_soundcloud_title(self):
        window = SimpleNamespace(expected=('экстрасенсорика', SOUNDCLOUD_TITLE), reading=True,
                                 closed=False, target=ALMOST_DAWN, finish_read=Mock())
        GeniusVerification.finish_genius(window, ALMOST_DAWN, json.dumps({
            'title': 'почти рассвет (Almost Dawn) Lyrics', 'credits': 'extrasensory', 'text': 'Текст',
        }))
        window.finish_read.assert_called_once_with(ALMOST_DAWN, 'Текст')
        window.finish_read.reset_mock()
        GeniusVerification.finish_genius(window, ALMOST_DAWN, json.dumps({
            'title': 'почти рассвет (Almost Dawn) Remix Lyrics', 'credits': 'extrasensory', 'text': 'Другой текст',
        }))
        window.finish_read.assert_not_called()

    def test_index_matches_are_available_without_gemini_key(self):
        native = Mock()
        choices, notice = search_lyrics_links('', 'экстрасенсорика', SOUNDCLOUD_TITLE, native,
                                             indexed=lambda: ([lyric_link(ALMOST_DAWN)], []),
                                             confirm=lambda choices: choices)
        self.assertEqual(choices, [lyric_link(ALMOST_DAWN)])
        self.assertIn('Tavily', notice)
        native.assert_not_called()

    def test_gemini_fallbacks_keep_google_search_and_reject_untrusted_urls(self):
        replies = [Mock(status_code=503), Mock(status_code=429),
                   Mock(status_code=200, json=Mock(return_value={'candidates': [{'content': {'parts': [
                       {'text': f'https://evil.test/song-lyrics\n{GENIUS}?utm_source=example\n{RERURA}'}]}}]}))]
        with patch('lyrics_gemini.requests.post', side_effect=replies) as post:
            choices = find_lyrics_links('x'*32, 'Test Artist', 'Test Song')
        self.assertEqual([choice['url'] for choice in choices], [GENIUS, RERURA])
        for call, model in zip(post.call_args_list, MODELS, strict=True):
            self.assertTrue(call.args[0].endswith(model + ':generateContent'))
            self.assertEqual(call.kwargs['json']['tools'], [{'google_search': {}}])
            self.assertFalse(call.kwargs['allow_redirects'])
        self.assertIsNone(lyric_link('https://rerura.com/russian/artist/test-123'))
        self.assertIsNone(lyric_link('https://genius.com:1234/test-lyrics'))

    def test_gemini_invalid_key_stops_without_other_models(self):
        with patch('lyrics_gemini.requests.post', return_value=Mock(status_code=403)) as post:
            with self.assertRaisesRegex(LyricsError, 'Проверь ключ Gemini'):
                find_lyrics_links('x'*32, 'Test Artist', 'Test Song')
        post.assert_called_once()

    def test_search_quota_falls_back_to_gemini_without_grounding(self):
        replies = [Mock(status_code=429) for _ in MODELS]
        replies.append(Mock(status_code=200, json=Mock(return_value={'candidates': [
            {'content': {'parts': [{'text': f'https://genius.com/Invented-lyrics\n{GENIUS}\n{RERURA}'}]}}
        ]})))
        with patch('lyrics_gemini.requests.post', side_effect=replies) as post:
            choices, notice = search_lyrics_links('x'*32, 'Test Artist', 'Test Song',
                                                lambda: [GENIUS, RERURA, 'https://example.com'],
                                                confirm=lambda choices: choices)
        self.assertEqual([choice['url'] for choice in choices], [GENIUS, RERURA])
        self.assertIn('Google Search через Gemini вернул 429', notice)
        self.assertIn('Gemini проверил совпадения', notice)
        payload = post.call_args.kwargs['json']
        self.assertNotIn('tools', payload)
        self.assertEqual(json.loads(payload['contents'][0]['parts'][0]['text'])['urls'], [GENIUS, RERURA])

    def test_total_gemini_quota_keeps_confirmed_provider_link_visible(self):
        with patch('lyrics_gemini.requests.post', return_value=Mock(status_code=429)) as post:
            choices, notice = search_lyrics_links('x'*32, 'Test Artist', 'Test Song', lambda: [GENIUS],
                                                 confirm=lambda choices: choices)
        self.assertEqual(choices, [lyric_link(GENIUS)])
        self.assertIn('TwitchTune подтвердил ссылки', notice)
        self.assertEqual(post.call_count, len(MODELS))

    def test_page_links_reuse_exact_results_when_other_provider_is_blocked(self):
        resolver = LyricsResolver(Mock())
        self.addCleanup(resolver.pool.shutdown)
        resolver.genius = Mock()
        resolver.rerura = Mock(links=Mock(side_effect=LyricsError('Нет доступа')))
        records = [{'source': 'Genius', 'sourceUrl': GENIUS, 'artistName': 'Test Artist', 'trackName': 'Test Song'}]
        self.assertEqual(resolver.search_page_links('Test Artist', 'Test Song', records), [GENIUS])
        resolver.genius.candidates.assert_not_called()
        resolver.rerura.links.assert_called_once()

    def test_single_ai_link_is_loaded_and_two_links_are_offered(self):
        row = {'id': 'track'}
        one = {'source': 'Genius', 'url': GENIUS}
        two = {'source': 'ReRuRa', 'url': RERURA}

        def synchronous(work, done, failed):
            done(work())

        for links in ([one], [one, two]):
            bridge = SimpleNamespace(lyrics={'id': 'track', 'artist': 'Artist', 'title': 'Song', 'ai': {}},
                main=SimpleNamespace(closing=False, run_async=synchronous, lyrics_resolver=Mock()), next_lyrics_revision=lambda: 1,
                publish=Mock(), load_ai_lyrics=Mock(), remember_lyrics=Mock())
            with patch('web_bridge.web_candidate', return_value=None), \
                    patch('web_bridge.search_lyrics_links', return_value=(links, '')):
                WebBridge.search_ai_lyrics(bridge, row, {})
            self.assertEqual(bridge.lyrics['ai']['choices'], links)
            self.assertFalse(bridge.lyrics['ai']['loading'])
            if len(links) == 1:
                bridge.load_ai_lyrics.assert_called_once_with(row, one)
            else:
                bridge.load_ai_lyrics.assert_not_called()

    def test_lyrics_reader_recovers_imported_text_selection_and_links_after_restart(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'queue.sqlite'
            store = QueueStore(path)
            ident = store.add('https://soundcloud.com/artist/song')
            store.update(ident, artist='Artist', track='Song', title='Song', manual_lyrics='Мой текст')
            row = store.get(ident)
            bridge = SimpleNamespace(main=SimpleNamespace(store=store, playing_track_id=lambda: None),
                                     next_lyrics_revision=lambda: 5, search_lyrics=Mock(), close_verification=Mock())
            bridge.remember_lyrics = MethodType(WebBridge.remember_lyrics, bridge)
            WebBridge.open_lyrics(bridge, row)
            bridge.lyrics['ai'] = {'id': 3, 'artist': 'Artist', 'title': 'Refined Song', 'loading': False,
                                   'opening': GENIUS, 'choices': [lyric_link(GENIUS), lyric_link(RERURA)],
                                   'verified': True}
            WebBridge.use_lyrics(bridge, row, {'artistName': 'Artist', 'trackName': 'Refined Song',
                                 'source': 'Genius', 'sourceUrl': GENIUS, 'plainLyrics': 'Текст из Genius'},
                                 'Artist', 'Refined Song')
            selected = bridge.lyrics['preferred']
            reading = {'key': selected, 'fontSize': 20, 'scrollTop': 120}
            WebBridge.lyrics_action(bridge, 'lyrics-close', ident, {'reading': reading})
            store.db.close()

            store = QueueStore(path)
            try:
                bridge.main.store = store
                WebBridge.open_lyrics(bridge, store.get(ident))
                view = bridge.lyrics
                self.assertEqual(view['title'], 'Refined Song')
                self.assertEqual(view['preferred'], selected)
                self.assertEqual(view['reading'], reading)
                self.assertEqual([record['plainLyrics'] for record in view['records']], ['Мой текст', 'Текст из Genius'])
                self.assertEqual(view['ai']['choices'], [lyric_link(GENIUS), lyric_link(RERURA)])
                self.assertNotIn('opening', view['ai'])
                self.assertFalse(view['ai']['loading'])
                bridge.search_lyrics.assert_not_called()

                manual = view['records'][0]['key']
                WebBridge.lyrics_action(bridge, 'lyrics-select', ident, {'key': manual})
                WebBridge.open_lyrics(bridge, store.get(ident))
                self.assertEqual(bridge.lyrics['preferred'], manual)
                old_reader = store.read_lyrics_reader(ident)
                old_reader['ai'].pop('verified')
                store.save_lyrics_reader(ident, old_reader)
                WebBridge.open_lyrics(bridge, store.get(ident))
                self.assertEqual(bridge.lyrics['ai']['choices'], [lyric_link(GENIUS)])
                store.delete(ident)
                self.assertEqual(store.read_lyrics_reader(ident), {})
            finally:
                store.db.close()

    def test_rerura_uses_song_search_form_and_only_exact_version(self):
        provider = ReruraProvider()
        home = '<form action="/lookup"><input type="search" name="query"></form>'
        found = ('<a href="/russian/test-artist-test-song-remix-456">Wrong</a>'
                 '<a href="/russian/test-artist-test-song-123">Correct</a>')
        body = ('<h1>Test Artist — Test Song</h1><main>'
                '<div class="lyrics-text">Строка<br><i>Другая</i> строка<button>Реклама</button></div></main>')
        with patch.object(provider, 'fetch', side_effect=[home, found, body]) as fetch:
            records = provider.search('Test Artist', 'Test Song')
        self.assertEqual(records[0]['plainLyrics'], 'Строка\nДругая строка')
        self.assertEqual(records[0]['sourceUrl'], RERURA)
        self.assertEqual(fetch.call_args_list[1].args[:2],
                         ('https://rerura.com/lookup', {'query': 'Test Artist Test Song'}))
        with self.assertRaises(ReruraVerificationRequired):
            rerura_record(RERURA, '<h1>Click if you are human</h1>', 'Test Artist', 'Test Song')

    def test_sources_report_first_result_before_slow_provider(self):
        started, released = Event(), Event()
        first = {'id': '42', 'source': 'LRCLIB', 'plainLyrics': 'Быстрый текст'}
        later = {'id': '13', 'source': 'ReRuRa', 'plainLyrics': 'Другой текст'}
        resolver = LyricsResolver(Mock(search=Mock(return_value=[first])))
        resolver.genius = Mock(search=Mock(return_value=[]))
        resolver.ovh = Mock(search=Mock(return_value=[]))

        def slow(*args, **kwargs):
            released.wait(3)
            return [later]

        resolver.rerura = Mock(search=slow)
        with ThreadPoolExecutor() as worker:
            result = worker.submit(resolver.search_sources, 'Artist', 'Song',
                                   progress=lambda texts: started.set() if first in texts else None)
            try:
                self.assertTrue(started.wait(2))
                self.assertFalse(result.done())
            finally:
                released.set()
            self.assertEqual(result.result(3), [later, first])
        resolver.pool.shutdown()

    def test_vk_reads_lyrics_id_from_the_exact_track(self):
        row = {'url': 'https://vk.ru/audio-123_456', 'source': 'VK', 'title': 'Test Artist — Test Song'}
        with patch('yt_dlp.YoutubeDL'), patch('vk_session.attach_vk_session', return_value=True), \
                patch('vk_web_api.web_audio_record', return_value={'lyrics_id': 12}) as details, \
                patch('vk_web_api.web_audio_lyrics', return_value={'text': 'Строка для теста'}) as lyrics:
            records = VKLyricsProvider().search(row, {'vk_auth': 'firefox'})
        self.assertEqual(details.call_args.args[-1], '-123_456')
        self.assertEqual(lyrics.call_args.args[-2:], ('-123_456', '12'))
        self.assertEqual(records[0]['plainLyrics'], 'Строка для теста')
