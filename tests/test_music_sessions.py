import os
from http.cookiejar import Cookie, CookieJar
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from music_sessions import clear_snapshot, snapshot_path, windows_protect
from vk_session import VKSessionError, attach_vk_session
from yandex_direct import YandexAccessError, attach_session


def cookie(name, domain, value='fixture-session'):
    return Cookie(0, name, value, None, False, domain, True, True, '/', True, True,
                  None, True, None, None, {}, False)


class Downloader:
    def __init__(self):
        self.cookiejar = CookieJar()


@unittest.skipUnless(os.name == 'nt', 'Windows user-bound storage')
class MusicSessionTests(unittest.TestCase):
    def test_inflight_session_keeps_the_profile_it_started_with(self):
        from app import Main

        owner = SimpleNamespace(cfg={'vk_profiles': {'yandex': 'first'}})
        settings = Main.service_settings(owner)
        owner.cfg['vk_profiles']['yandex'] = 'next'
        self.assertEqual(settings['vk_profiles']['yandex'], 'first')

    def test_vk_reuses_encrypted_snapshot_when_open_browser_is_locked(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = {'vk_auth': 'chrome', '_local_auth_directory': directory}
            original = [cookie('remixsid', '.vk.ru'), cookie('other', '.example.com')]
            with patch('vk_session.extract_cookies_from_browser', return_value=original):
                self.assertTrue(attach_vk_session(Downloader(), settings, refresh=True))
            stored = snapshot_path(settings, 'vk').read_bytes()
            self.assertNotIn(b'fixture-session', stored)
            self.assertNotIn(b'example.com', windows_protect(stored, decrypt=True))
            with patch('vk_session.extract_cookies_from_browser', side_effect=PermissionError('locked')) as read:
                active = Downloader()
                self.assertTrue(attach_vk_session(active, settings))
                read.assert_not_called()
                self.assertEqual([item.domain for item in active.cookiejar], ['.vk.ru'])
                self.assertTrue(attach_vk_session(Downloader(), settings, refresh=True))
                read.assert_called_once()
            with patch('vk_session.extract_cookies_from_browser', return_value=[]):
                self.assertTrue(attach_vk_session(Downloader(), settings, refresh=True))
            with patch('vk_session.extract_cookies_from_browser', side_effect=PermissionError('locked')):
                clear_snapshot(settings, 'vk')
                with self.assertRaises(VKSessionError):
                    attach_vk_session(Downloader(), settings)

    def test_yandex_snapshot_is_bound_to_the_selected_browser_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / 'YandexDefault'
            profile.mkdir()
            settings = {'yandex_auth': 'yandex', '_local_auth_directory': directory,
                        'yandex_profiles': {'yandex': str(profile)}}
            with patch('yandex_direct.extract_cookies_from_browser',
                       return_value=[cookie('Session_id', '.yandex.ru')]):
                attach_session(Downloader(), settings)
            with patch('yandex_direct.extract_cookies_from_browser', side_effect=PermissionError('busy')):
                active = Downloader()
                attach_session(active, settings)
                self.assertEqual([item.name for item in active.cookiejar], ['Session_id'])
                other = Path(directory) / 'Other'
                other.mkdir()
                settings['yandex_profiles']['yandex'] = str(other)
                with self.assertRaises(YandexAccessError):
                    attach_session(Downloader(), settings)
