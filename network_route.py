"""Send VK and Yandex HTTPS connections through the separate RU process."""
import base64
from contextlib import contextmanager
import ctypes
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import secrets
import select
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from urllib.parse import urlsplit

import requests

RU_DOMAINS = ('yandex.ru', 'yandex.net', 'yandex.com', 'yandex.kz', 'yandex.by', 'yandex.uz',
              'yastatic.net', 'vk.ru', 'vk.com', 'vkvideo.ru', 'vkuseraudio.net',
              'vkuseraudio.ru', 'useraudio.net', 'userapi.com', 'vk-cdn.net')
_engine = None


def russian_host(host):
    host = (host or '').lower().rstrip('.')
    return any(host == root or host.endswith('.' + root) for root in RU_DOMAINS)


def network_options(url):
    try:
        parts = urlsplit(url)
        routed = parts.scheme in ('https', 'http') and russian_host(parts.hostname)
    except ValueError:
        routed = False
    if not routed or _engine is None:
        return {}
    proxy = _engine.proxy()
    return {'proxies': {'https': proxy, 'http': proxy}}


def youtube_network_options(url):
    if options := network_options(url):
        return {'proxy': options['proxies']['https']}
    return {}


def routed_get(url, **kwargs):
    return requests.get(url, **network_options(url), **kwargs)


class RussianEngine:
    def __init__(self, entry):
        self.entry = entry
        self.process = None
        self.address = ''
        self.lock = threading.Lock()
        self.closed = False
        self.directory = TemporaryDirectory(prefix='twitchtune-network-')

    @property
    def running(self):
        return self.process is not None and self.process.poll() is None and bool(self.address)

    def proxy(self):
        with self.lock:
            if self.closed:
                raise requests.exceptions.ProxyError('Движок twitchtune_RU остановлен.')
            if self.running:
                return self.address
            folder = Path(self.directory.name)
            token = secrets.token_hex(24)
            config = folder / 'worker.json'
            ready = folder / 'ready'
            ready.unlink(missing_ok=True)
            config.write_text(json.dumps({'parent': os.getpid(), 'token': token}), encoding='ascii')
            try:
                self.process = subprocess.Popen([*self.entry, '--network-worker', str(config)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and self.process.poll() is None:
                    try:
                        port = int(ready.read_text(encoding='ascii'))
                        if 0 < port < 65536:
                            self.address = f'http://tt:{token}@127.0.0.1:{port}'
                            return self.address
                    except (OSError, ValueError):
                        time.sleep(.05)
            except OSError:
                pass
            finally:
                config.unlink(missing_ok=True)
            if self.process is not None and self.process.poll() is None:
                self.process.kill()
                self.process.wait(timeout=3)
            self.address = ''
            raise requests.exceptions.ProxyError('Движок twitchtune_RU не запустился.')

    def close(self):
        with self.lock:
            self.closed = True
            if self.process is not None and self.process.poll() is None:
                self.process.terminate()
                self.process.wait(timeout=4)
            self.directory.cleanup()


@contextmanager
def routed_network(entry_path):
    global _engine
    entry = ([str(Path(sys.executable).with_name('twitchtune_RU.exe'))]
             if getattr(sys, 'frozen', False) else [sys.executable, str(entry_path)])
    engine = RussianEngine(entry)
    _engine = engine
    try:
        try:
            engine.proxy()
        except requests.exceptions.ProxyError:
            pass
        yield engine
    finally:
        _engine = None
        engine.close()


def connect_public(host, port):
    for family, kind, protocol, _, address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(address[0]).is_global:
            continue
        connection = socket.socket(family, kind, protocol)
        try:
            connection.settimeout(8)
            connection.connect(address)
            return connection
        except OSError:
            connection.close()
    raise OSError('Сервис не принял сетевое соединение.')


class TunnelHandler(BaseHTTPRequestHandler):
    rbufsize = 0

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, *_):
        pass

    def do_CONNECT(self):
        auth = self.headers.get('Proxy-Authorization', '').encode('utf-8')
        if not hmac.compare_digest(auth, self.server.auth):
            self.send_response(407)
            self.send_header('Proxy-Authenticate', 'Basic realm="TwitchTune RU"')
            self.end_headers()
            return
        try:
            target = urlsplit('https://' + self.path)
            host = target.hostname or ''
            allowed = target.port == 443 and not target.path and not target.query and not target.fragment
            allowed = allowed and not target.username and not target.password and russian_host(host)
        except ValueError:
            allowed = False
        if not allowed:
            self.send_error(403)
            return
        if not self.server.slots.acquire(blocking=False):
            self.send_error(503)
            return
        try:
            try:
                upstream = connect_public(host, 443)
            except OSError:
                self.send_error(502)
                return
            with upstream:
                self.send_response_only(200, 'Connection Established')
                self.end_headers()
                self.connection.settimeout(15)
                upstream.settimeout(15)
                while readable := select.select([self.connection, upstream], [], [], 75)[0]:
                    for source in readable:
                        block = source.recv(65536)
                        if not block:
                            return
                        (upstream if source is self.connection else self.connection).sendall(block)
        except OSError:
            pass
        finally:
            self.server.slots.release()


def watch_parent(pid, server):
    if os.name != 'nt':
        while os.getppid() == pid:
            time.sleep(.5)
    else:
        kernel = ctypes.WinDLL('kernel32')
        kernel.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if handle:
            kernel.WaitForSingleObject(handle, 0xffffffff)
            kernel.CloseHandle(handle)
    server.shutdown()


def run_network_worker(config):
    path = Path(config)
    try:
        values = json.loads(path.read_text(encoding='ascii'))
        token, parent = values['token'], int(values['parent'])
        with ThreadingHTTPServer(('127.0.0.1', 0), TunnelHandler) as server:
            server.auth = b'Basic ' + base64.b64encode(('tt:' + token).encode('ascii'))
            server.slots = threading.BoundedSemaphore(18)
            (path.parent / 'ready').write_text(str(server.server_port), encoding='ascii')
            threading.Thread(target=watch_parent, args=(parent, server), daemon=True).start()
            server.serve_forever()
    except (OSError, TypeError, ValueError, KeyError):
        return 1
    return 0
