from base64 import b64encode
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import socket
from threading import BoundedSemaphore, Thread
import unittest
from unittest.mock import Mock, patch

import network_route


class NetworkRouteTests(unittest.TestCase):
    def test_only_vk_and_yandex_are_sent_to_ru(self):
        route = Mock()
        route.proxy.return_value = 'http://tt:example@127.0.0.1:1234'
        with patch.object(network_route, '_engine', route):
            for url in ('https://m.vk.ru/audio-1_2', 'https://s123.vkuseraudio.net/file.mp3',
                        'https://api.music.yandex.net/tracks/123', 'https://s3-private.mds.yandex.net/song'):
                self.assertEqual(network_route.youtube_network_options(url), {'proxy': route.proxy.return_value})
            for url in ('https://generativelanguage.googleapis.com', 'https://soundcloud.com',
                        'https://open.spotify.com', 'https://yandex.ru.example.com', 'https://genius.com'):
                self.assertEqual(network_route.network_options(url), {})

    def test_ru_proxy_requires_auth_and_connects_only_allowed_https(self):
        auth = b'Basic ' + b64encode(b'tt:test-key')
        with ThreadingHTTPServer(('127.0.0.1', 0), network_route.TunnelHandler) as server:
            server.auth = auth
            server.slots = BoundedSemaphore(2)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            expected = (('music.yandex.ru:443', {}, 407),
                        ('soundcloud.com:443', {'Proxy-Authorization': auth.decode()}, 403),
                        ('music.yandex.ru:80', {'Proxy-Authorization': auth.decode()}, 403))
            try:
                for host, headers, status in expected:
                    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=2)
                    try:
                        connection.request('CONNECT', host, headers=headers)
                        self.assertEqual(connection.getresponse().status, status)
                    finally:
                        connection.close()
                outer, inner = socket.socketpair()
                with outer, inner, patch.object(network_route, 'connect_public', return_value=outer) as outgoing:
                    inner.settimeout(2)
                    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=2)
                    try:
                        connection.set_tunnel('music.yandex.ru', 443, {'Proxy-Authorization': auth.decode()})
                        connection.connect()
                        connection.sock.sendall(b'from desktop')
                        self.assertEqual(inner.recv(64), b'from desktop')
                        inner.sendall(b'from service')
                        self.assertEqual(connection.sock.recv(64), b'from service')
                        outgoing.assert_called_once_with('music.yandex.ru', 443)
                    finally:
                        connection.close()
            finally:
                server.shutdown()
                thread.join(2)
