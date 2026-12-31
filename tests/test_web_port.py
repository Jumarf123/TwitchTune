from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from web_server import LocalWebServer


class LocalPortTests(unittest.TestCase):
    def test_auto_port_is_high_and_retries_if_busy_without_closing_spectrum(self):
        root = Path.cwd()
        bridge = Mock()
        with LocalWebServer(Mock(), root, root) as occupied:
            self.assertTrue(49152 <= occupied.server_port <= 65535)
            choices = [(occupied.server_port - 49152 + i) % 16384 for i in range(16)]
            with patch('web_server.secrets.randbelow', side_effect=choices):
                with LocalWebServer(bridge, root, root) as server:
                    self.assertNotEqual(server.server_port, occupied.server_port)
                    self.assertEqual(server.server_address[0], '127.0.0.1')
                    bridge.spectrum_feed.close.assert_not_called()
                bridge.spectrum_feed.close.assert_called_once()

    def test_explicit_busy_port_is_not_silently_changed(self):
        root = Path.cwd()
        with LocalWebServer(Mock(), root, root) as occupied:
            with self.assertRaises(OSError):
                LocalWebServer(Mock(), root, root, occupied.server_port)
