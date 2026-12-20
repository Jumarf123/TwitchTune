import unittest
from unittest.mock import patch

from browser_links import launch, open_extensions, setup_url


class BrowserSetupTests(unittest.TestCase):
    def test_open_normal_tabs_and_never_close_or_change_an_open_profile(self):
        with patch.dict('os.environ', {'ProgramFiles': 'C:/Programs'}), patch('pathlib.Path.is_file',return_value=True), patch('browser_links.subprocess.Popen') as start:
            for browser in ('chrome','edge','yandex','opera'):
                self.assertTrue(launch(setup_url('twitch'),browser))
                self.assertEqual(start.call_args.args[0][1:],['https://dev.twitch.tv/console/apps'])
            self.assertTrue(open_extensions('chrome'))
            self.assertEqual(start.call_args.args[0][1:],['chrome://extensions/'])
            self.assertFalse(open_extensions('opera'))

    def test_system_fallback_and_known_urls(self):
        with patch('pathlib.Path.is_file',return_value=False), patch('browser_links.webbrowser.open',return_value=True) as fallback:
            self.assertTrue(launch(setup_url('chat','channel_1'),'opera'))
            fallback.assert_called_once_with('https://www.twitch.tv/popout/channel_1/chat?popout=',new=2)
        for page in ('http://invalid', 'chat'):
            with self.assertRaises(ValueError):
                setup_url(page,'evil/path')
