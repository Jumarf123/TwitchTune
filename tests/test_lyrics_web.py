import json
import time
import unittest
from threading import Event
from unittest.mock import Mock, patch

import lyrics_web as web
from lyrics_auto import auto_lookup
from lyrics_gemini import QuotaExceeded
from lyrics_index import search_web_index

URL = "https://lirik.web.id/a/artist/lirik-lagu-artist-song/"
TEXT = "Город разбудил трамвай на рассвете\nВетер переходит улицу пешком\nУтро пишет на окне карандашом"
HTML = "<h1>lirik lagu Artist - Song</h1><p>" + TEXT.replace("\n", "<br>") + "</p>"
ROW = dict(
    source="SoundCloud",
    artist="Artist",
    title="Song",
    url="https://soundcloud.com/artist/song?secret_token=do-not-share",
)


class WebLyricsTests(unittest.TestCase):
    def setUp(self):
        for name, value in [("get_index_key", ""), ("get_gemini_key", ""), ("lirik_links", [])]:
            p = patch.object(web, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.resolver = Mock()
        self.resolver.rerura.fetch.return_value = HTML
        self.ask = Mock(return_value={"urls": [URL]})

    def discover(self, **kwargs):
        end = time.monotonic() + 2
        return web.discover(
            ".",
            self.resolver,
            "Artist",
            "Song",
            lambda: time.monotonic() >= end,
            ask=self.ask,
            row=ROW,
            **kwargs,
        )

    def test_codex_search_without_keys_only_receives_public_metadata(self):
        self.assertEqual(self.discover()["plainLyrics"], TEXT)
        args = self.ask.call_args
        self.assertTrue(args.kwargs["web"])
        context = json.loads(args.args[1].splitlines()[-1])
        self.assertEqual(context["soundcloud"], "https://soundcloud.com/artist/song")
        self.assertEqual(context["title"], "Song")
        self.assertNotIn("secret_token", args.args[1])
        self.assertFalse(web.soundcloud_url(dict(ROW, url="https://soundcloud.com/user/song/s-private")))
        self.assertFalse(web.soundcloud_url(dict(ROW, url="file:///music/recording")))

    def test_gemini_quota_does_not_cancel_or_duplicate_codex(self):
        web.get_gemini_key.return_value = "fixture"
        called = Event()

        def fail(*args, **kwargs):
            called.set()
            raise QuotaExceeded("429")

        def codex(*args, **kwargs):
            self.assertTrue(called.wait(1))
            return {"urls": [URL]}

        self.ask.side_effect = codex
        with (
            patch.object(web, "GEMINI_COOLDOWN", 0),
            patch.object(web, "generate", side_effect=fail) as service,
        ):
            self.assertEqual(self.discover()["plainLyrics"], TEXT)
            self.ask.assert_called_once()
            self.assertEqual(self.discover()["plainLyrics"], TEXT)
            service.assert_called_once()

    def test_parallel_indexes_support_unlisted_domain_and_deduplicate(self):
        web.get_index_key.return_value = "fixture"
        self.ask.return_value = {"urls": []}
        ready = Event()

        def search(provider, key, query, cancelled):
            if provider == "serper":
                ready.set()
            else:
                self.assertTrue(ready.wait(1))
            return [("https://new-lyrics.example/song/345", "Artist - Song Lyrics")]

        with (
            patch.object(web, "search_web_index", side_effect=search) as searches,
            patch.object(
                web,
                "extract",
                return_value=[("https://new-lyrics.example/song/345", "Artist - Song Lyrics", TEXT)],
            ) as reader,
        ):
            self.assertEqual(self.discover()["plainLyrics"], TEXT)
            self.assertGreaterEqual(searches.call_count, 2)
            reader.assert_called_once()
        self.resolver.rerura.fetch.assert_not_called()

    def test_broad_queries_omit_domain_restrictions_and_do_not_return_snippets(self):
        response = Mock(status_code=200)
        response.json.return_value = {
            "organic": [{"link": URL, "title": "Artist Song", "snippet": "untrusted"}],
            "results": [{"url": URL, "title": "Artist Song", "content": "untrusted"}],
        }
        with patch("lyrics_index.requests.post", return_value=response) as post:
            for provider in ("tavily", "serper"):
                self.assertEqual(
                    search_web_index(provider, "test", "Artist Song", lambda: False), [(URL, "Artist Song")]
                )
                data = post.call_args.kwargs["json"]
                self.assertNotIn("include_domains", data)
                self.assertNotIn("site:", data.get("q", ""))

    def test_shazam_checks_returned_heading_and_discards_credits(self):
        html = "<title>Song - Different</title>" + "".join(
            '<div class="x_lyricLine color">' + line + "</div>" for line in TEXT.splitlines()
        )
        self.resolver.rerura.fetch.return_value = html
        self.ask.return_value = {"urls": ["https://www.shazam.com/song/123/song"]}
        self.assertIsNone(self.discover())
        self.resolver.rerura.fetch.return_value = html.replace("Different", "Artist")
        self.assertEqual(self.discover()["plainLyrics"], TEXT)
        heading, body = web.markdown_song(
            "# Song\n[Artist](https://www.shazam.com/artist/name/10)\n"
            "## [LYRICS](https://example.com)\n## Lyrics\n" + TEXT + "\nWritten by: Name\n## Credits\nMore"
        )
        self.assertTrue(web.matches(heading, "Artist", "Song"))
        self.assertEqual(body, TEXT)

    def test_multiline_annotation_link_preserves_all_verse_lines(self):
        _, body = web.markdown_song("## Song Lyrics\n[" + TEXT + "](https://genius.com/123/song)\n## About")
        self.assertEqual(body, TEXT)

    def test_lirik_discards_promotion_and_non_song_text(self):
        heading, body = web.lirik_song(HTML + '<p><a href="/more">Links</a></p><p>More ads</p>')
        self.assertEqual(body, TEXT)
        self.assertTrue(web.matches(heading, "Artist", "Song"))
        self.assertFalse(web.clean_text("Click if you are human"))
        self.assertFalse(web.matches("Artist - Song remix", "Artist", "Song"))
        self.assertTrue(web.matches("Song (feat. Friend) - Artist: Song Lyrics", "Artist， Friend", "Song"))
        self.assertFalse(web.matches("Other - Song", "Artist", "Song"))

    def test_content_search_finds_unknown_filename_and_rejects_wrong_words(self):
        self.assertEqual(
            web.discover(
                ".",
                self.resolver,
                "",
                "1.mp3",
                lambda: False,
                ask=self.ask,
                phrase="город разбудил трамвай на рассвете ветер",
            )["plainLyrics"],
            TEXT,
        )
        self.assertIsNone(
            web.discover(
                ".",
                self.resolver,
                "",
                "1.mp3",
                lambda: False,
                ask=self.ask,
                phrase="здесь совсем другой текст с другими словами",
            )
        )

    def test_completed_audio_does_not_hide_late_published_version(self):
        for provider in ("genius", "rerura", "ovh", "lrclib"):
            getattr(self.resolver, provider).search.return_value = []
        self.resolver.genius.search_excerpt.return_value = []
        ready = Event()

        def find(*args, phrase="", **kwargs):
            if not phrase:
                return None
            self.assertTrue(ready.wait(1))
            return dict(plainLyrics=TEXT, source="lirik.web.id")

        def listen(*args, **kwargs):
            ready.set()
            return dict(parts=[dict(text=TEXT)])

        with (
            patch("lyrics_auto.web_candidate", side_effect=find),
            patch("lyrics_auto.transcribe", side_effect=listen),
        ):
            found = auto_lookup(
                ".",
                self.resolver,
                None,
                dict(ROW, source="local"),
                ["test"],
                Mock(),
                lambda: False,
                timeout=2,
            )
        self.assertEqual(found["record"]["plainLyrics"], TEXT)

    def test_never_connect_directly_to_untrusted_hosts(self):
        for url in (
            "https://localhost/lyrics",
            "https://127.0.0.1/song",
            "https://site.test/song",
            "https://www.shazam.com@localhost/test",
            "https://example.org/song.mp3",
        ):
            self.assertEqual(web.public_url(url), "")
        self.assertIsNone(
            web.direct_page(self.resolver, "https://external.org/track", "Artist", "Song", lambda: False)
        )
        self.resolver.rerura.fetch.assert_not_called()
