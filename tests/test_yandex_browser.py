"""Browser discovery uses the selected profile without falling back to Chrome."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from browser_session import browser_cookie_source


class YandexBrowserTests(unittest.TestCase):
    def test_last_used_yandex_profile_and_explicit_path(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'LOCALAPPDATA': directory}):
            root = Path(directory) / 'Yandex' / 'YandexBrowser' / 'User Data'
            preferred = root / 'Profile 3'
            (preferred / 'Network').mkdir(parents=True)
            (preferred / 'Network' / 'Cookies').touch()
            (root / 'Local State').write_text(json.dumps({'profile': {'last_used': 'Profile 3'}}))
            self.assertEqual(browser_cookie_source('yandex'), ('chrome', str(preferred.resolve())))
            self.assertEqual(browser_cookie_source('yandex', str(preferred)), ('chrome', str(preferred.resolve())))

    def test_missing_yandex_never_reads_the_normal_chrome_profile(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'LOCALAPPDATA': directory}):
            chrome = Path(directory) / 'Google' / 'Chrome' / 'User Data' / 'Default'
            chrome.mkdir(parents=True)
            (chrome / 'Cookies').touch()
            with self.assertRaises(FileNotFoundError):
                browser_cookie_source('yandex')
            self.assertEqual(browser_cookie_source('chrome', 'Default'), ('chrome', 'Default'))
