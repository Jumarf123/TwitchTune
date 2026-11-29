"""Regression coverage for the web profile migration and shared VK URLs."""
import tempfile
import unittest
import struct
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from mutagen.id3 import ID3, TIT2

from core import QueueStore, parse_link
from local_audio import import_mp3
from ratings import BEAT_CRITERIA, CRITERIA, beat_details, details
from recording_identity import mp3_recording_hash, recording_keys
from vk_audio import extract_vk_audio, vk_audio_id, vk_audio_url
from web_bridge import WebBridge
from yandex_direct import YandexSessionRequired, attach_session
from web_waveform import peaks_from_pcm


class WebReviewTests(unittest.TestCase):
    def test_waveform_preserves_quiet_and_loud_regions(self):
        pcm = struct.pack('<8h', 0, 0, -1000, 1000, -4000, 3000, 0, 0)
        first, quiet, loud, last = peaks_from_pcm(pcm, bars=4)
        self.assertEqual((first, loud, last), (0, 1, 0))
        self.assertTrue(0 < quiet < loud)

    def test_repeat_identity_and_first_listen_and_rating_survive_requeue(self):
        shared = 'https://music.yandex.ru/album/41312302/track/149619433?utm_medium=copy_link'
        alternate = 'https://music.yandex.ru/track/149619433'
        with tempfile.TemporaryDirectory() as directory:
            store = QueueStore(Path(directory) / 'state.sqlite3')
            try:
                one = store.add(shared)
                store.finish(one)
                self.assertGreater(store.get(one)['listened_at'], 0)
                store.rate(one, 7)
                before = store.get(one)
                store.requeue(one)
                store.rate(one, 8)
                after = store.get(one)
                self.assertEqual(after['rated_at'], before['rated_at'])
                self.assertEqual(after['listened_at'], before['listened_at'])
                two = store.add(alternate)
                self.assertEqual(recording_keys(after), recording_keys(store.get(two)))
            finally:
                store.db.close()

    def test_legacy_mp3_marks_retagged_copies_before_and_after_first_listen(self):
        fixture = (Path(__file__).parent / 'fixtures' / 'silence-6s.mp3').read_bytes()
        with ExitStack() as resources:
            root = Path(resources.enter_context(tempfile.TemporaryDirectory()))
            original = root / 'original.mp3'
            original.write_bytes(fixture)
            tagged = root / 'renamed.mp3'
            tagged.write_bytes(fixture)
            tags = ID3()
            tags.add(TIT2(encoding=3, text=['Новое название']))
            tags.save(tagged)
            self.assertNotEqual(original.read_bytes(), tagged.read_bytes())
            store = QueueStore(root / 'state.sqlite3')
            resources.callback(store.db.close)
            legacy = 'a' * 32
            store.add_local(dict(id=legacy, title='Старый импорт', duration=6, path=str(original)))
            early_copy = import_mp3(store, root / 'tracks', tagged, 'Первый зритель')
            store.backfill_recording_hashes(mp3_recording_hash)

            def marks():
                model = WebBridge.read_library(SimpleNamespace(profile_key=None), store)
                return {row['id']: row['heardBefore'] for row in model['queue']}

            self.assertFalse(marks()[early_copy])
            store.finish(legacy)
            self.assertTrue(marks()[early_copy])
            self.assertEqual(store.get(legacy)['status'], 'Ждёт оценки')
            late_copy = import_mp3(store, root / 'tracks', tagged, 'Другой зритель')
            self.assertTrue(marks()[late_copy])

    def test_listened_album_song_and_canonical_download_mark_separate_requests(self):
        with ExitStack() as resources:
            root = Path(resources.enter_context(tempfile.TemporaryDirectory()))
            store = QueueStore(root / 'state.sqlite3')
            resources.callback(store.db.close)
            track_url = 'https://soundcloud.com/artist/recording'
            short_url = 'https://on.soundcloud.com/aBCdef'
            album, (child,) = store.add_album(dict(url='https://soundcloud.com/artist/sets/album',
                title='Альбом', source='SoundCloud', tracks=[{'url': short_url}]), 'local')
            store.update(child, recording_url=track_url)
            duplicate = store.add(track_url)
            distinct = store.add('https://soundcloud.com/artist/other')
            store.finish(distinct, 'Пропущено')
            store.mark_album_track_listened(child)
            model = WebBridge.read_library(SimpleNamespace(profile_key=None), store)
            marks = {row['id']: row['heardBefore'] for row in model['queue']}
            self.assertTrue(marks[duplicate])
            self.assertFalse(marks[distinct])
            self.assertFalse(marks[store.album_request(album)['id']])

    def test_yandex_without_selected_source_is_a_session_error(self):
        with self.assertRaises(YandexSessionRequired):
            attach_session(Mock(), {})

    def test_track_and_beat_use_the_same_legacy_history_without_mixing_criteria(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / 'queue.sqlite3'
            store = QueueStore(db)
            self.addCleanup(store.db.close)
            track = store.add('https://youtu.be/aaaaaaaaaaa', 'viewer')
            beat = store.add('https://youtu.be/bbbbbbbbbbb', 'viewer')
            track_scores = {key: 6 for key, _ in CRITERIA}
            beat_scores = {key: 5 for key, _ in BEAT_CRITERIA}
            self.assertEqual(store.rate_criteria(track, track_scores, False, 'track'), 66)
            with self.assertRaises(ValueError):
                store.rate_beat(beat, {**beat_scores, 'bass': 0})
            store.finish(beat)
            self.assertEqual(store.get(beat)['status'], 'Ждёт оценки')
            self.assertEqual(store.rate_beat(beat, beat_scores, 'beat'), 55)
            store.update(beat, manual_lyrics='Свой текст')
            store.db.close()
            restored = QueueStore(db)
            try:
                self.assertEqual(beat_details(restored.get(beat))['scores'], beat_scores)
                self.assertEqual(restored.rows('history')[0]['id'], beat)
                self.assertEqual(details(restored.get(track))['text_enabled'], False)
                self.assertEqual(restored.get(beat)['manual_lyrics'], 'Свой текст')
                self.assertEqual(restored.profiles()[0]['average66'], 60.5)
            finally:
                restored.db.close()


class VKShareTests(unittest.TestCase):
    def test_shared_track_normalization_preserves_access_key_and_exact_id(self):
        share = 'https://vk.com/music?z=audio-123_456_Access7'
        self.assertEqual(parse_link(share), (share, 'VK'))
        self.assertEqual(vk_audio_url(share), 'https://vk.com/audio-123_456_Access7')
        self.assertEqual(vk_audio_id(share), '-123_456')
        self.assertEqual(vk_audio_url('https://music.vk.ru/?audio=123_456'), 'https://vk.ru/audio123_456')
        for invalid in ('https://vk.ru/music?z=audio_playlist123_456',
                        'https://vk.ru/music?z=audio123_456&audio=123_457',
                        'https://example.org/music?z=audio123_456'):
            with self.subTest(invalid=invalid):
                self.assertEqual(vk_audio_url(invalid), '')

    def test_shared_link_reaches_existing_authenticated_extractor(self):
        ydl = Mock()
        with patch('vk_audio.attach_vk_session', return_value=True):
            result = extract_vk_audio(ydl, 'https://vk.ru/music?z=audio123_456')
        self.assertIs(result, ydl.extract_info.return_value)
        self.assertEqual(ydl.extract_info.call_args.args, ('https://vk.ru/audio123_456',))
        self.assertTrue(ydl.add_info_extractor.call_args.args[0].authenticated)


if __name__ == '__main__':
    unittest.main()
