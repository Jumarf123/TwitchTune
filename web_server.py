"""Serve the production web interface to the local browser."""
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit
import errno
import hmac
import json
import mimetypes
import re
import secrets
import threading
from tempfile import TemporaryDirectory
import uuid

from limits import MAX_TRACK_BYTES
from local_audio import import_mp3


class LocalWebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, bridge, files, profile, port=0):
        self.bridge, self.files, self.profile = bridge, files.resolve(), profile.resolve()
        # A custom Windows dynamic port range can include ports blocked by Chromium.
        # Bind directly, without a separate probe that could race another process.
        for attempt in range(16):
            candidate = port or 49152 + secrets.randbelow(16384)
            try:
                super().__init__(('127.0.0.1', candidate), Handler)
                break
            except OSError as exc:
                if port or attempt == 15 or exc.errno not in (errno.EADDRINUSE, errno.EACCES):
                    raise
        self.host = f'127.0.0.1:{self.server_port}'
        self.origin = 'http://' + self.host
        self.token = secrets.token_urlsafe(32)
        self.upload_slots = threading.BoundedSemaphore(2)
        self.spectrum_slots = threading.BoundedSemaphore(4)

    @property
    def launch_url(self):
        return self.origin + '/#session=' + self.token

    def server_close(self):
        if hasattr(self, 'host'):
            self.bridge.spectrum_feed.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def safe_host(self):
        if self.headers.get('Host') != self.server.host:
            self.json_response(HTTPStatus.FORBIDDEN, {'error': 'Недопустимый адрес.'})
            return False
        return True

    def authorized(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get('Cookie', ''))
        except ValueError:
            return False
        session = cookie.get('twitchtune_web')
        return bool(session and hmac.compare_digest(session.value.encode('utf-8'), self.server.token.encode('ascii')))

    def json_response(self, status, data, headers=()):
        payload = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.response(status, payload, 'application/json; charset=utf-8', headers)

    def response(self, status, payload, mime, headers=()):
        try:
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Security-Policy',
                             "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
            for key, value in headers:
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if not self.safe_host():
            return
        path = urlsplit(self.path).path
        if path.startswith('/api/'):
            if not self.authorized():
                self.json_response(HTTPStatus.UNAUTHORIZED, {'error': 'Открой TwitchTune из программы запуска.'})
                return
            if path == '/api/state':
                tag, payload = self.server.bridge.publication
                headers = [('ETag', tag)]
                if self.headers.get('If-None-Match') == tag:
                    self.response(HTTPStatus.NOT_MODIFIED, b'', 'application/json', headers)
                else:
                    self.response(HTTPStatus.OK, payload, 'application/json; charset=utf-8', headers)
                return
            if path == '/api/spectrum':
                self.stream_spectrum()
                return
            match = re.fullmatch(r'/api/cover/([a-zA-Z0-9_-]{1,96})', path)
            if match:
                cover = self.server.bridge.cover_path(match[1])
                if cover:
                    self.serve_file(cover, allowed_root=self.server.profile, limit=8 * 1024 * 1024)
                    return
            self.json_response(HTTPStatus.NOT_FOUND, {'error': 'Запись не найдена.'})
            return
        if path == '/':
            relative = 'index.html'
        elif path in ('/favicon.svg', '/eclipse.png', '/oswald-cyrillic-600-normal.woff2', '/oswald-latin-600-normal.woff2') or path.startswith('/assets/'):
            relative = unquote(path[1:])
        else:
            self.json_response(HTTPStatus.NOT_FOUND, {'error': 'Страница не найдена.'})
            return
        self.serve_file(self.server.files / relative, allowed_root=self.server.files)

    def stream_spectrum(self):
        if not self.server.spectrum_slots.acquire(blocking=False):
            self.json_response(HTTPStatus.TOO_MANY_REQUESTS, {'error': 'Слишком много открытых окон.'})
            return
        try:
            self.connection.settimeout(5)
            self.send_response(HTTPStatus.OK)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Connection', 'close')
            self.end_headers()
            version = -1
            while (frame := self.server.bridge.spectrum_feed.next_event(version)) is not None:
                version, event = frame
                self.wfile.write(event)
                self.wfile.flush()
        except (OSError, TimeoutError):
            pass
        finally:
            self.server.spectrum_slots.release()

    def serve_file(self, path, *, allowed_root, limit=32 * 1024 * 1024):
        try:
            resolved = Path(path).resolve(strict=True)
            if not resolved.is_relative_to(allowed_root) or resolved.stat().st_size > limit:
                raise OSError
            mime = mimetypes.guess_type(resolved.name)[0] or 'application/octet-stream'
            if resolved.suffix == '.js':
                mime = 'text/javascript'
            if allowed_root != self.server.files and mime not in ('image/png', 'image/jpeg', 'image/webp', 'image/gif'):
                raise OSError
            self.response(HTTPStatus.OK, resolved.read_bytes(), mime)
        except OSError:
            self.json_response(HTTPStatus.NOT_FOUND, {'error': 'Файл недоступен.'})

    def body_size(self, limit):
        size = int(self.headers.get('Content-Length', '0'))
        if not 0 < size <= limit:
            raise ValueError('Размер запроса превышает лимит или файл пуст.')
        return size

    def read_json(self):
        if self.headers.get_content_type() != 'application/json':
            raise ValueError('Ожидаются данные JSON.')
        payload = json.loads(self.rfile.read(self.body_size(1024 * 1024)))
        if not isinstance(payload, dict):
            raise ValueError('Неверный формат запроса.')
        return payload

    def do_POST(self):
        if not self.safe_host():
            return
        if self.headers.get('Origin') != self.server.origin:
            self.json_response(HTTPStatus.FORBIDDEN, {'error': 'Запрос должен прийти из TwitchTune.'})
            return
        path = urlsplit(self.path).path
        self.connection.settimeout(30)
        try:
            if path == '/api/session':
                token = self.read_json().get('token')
                if not isinstance(token, str) or not hmac.compare_digest(token.encode('utf-8'), self.server.token.encode('ascii')):
                    self.json_response(HTTPStatus.UNAUTHORIZED, {'error': 'Ссылка устарела. Открой TwitchTune заново.'})
                    return
                cookie = 'twitchtune_web=' + self.server.token + '; HttpOnly; SameSite=Strict; Path=/'
                self.json_response(HTTPStatus.OK, {'ok': True}, [('Set-Cookie', cookie)])
                return
            if not self.authorized():
                self.json_response(HTTPStatus.UNAUTHORIZED, {'error': 'Сеанс TwitchTune завершён.'})
                return
            if path == '/api/action':
                data = self.read_json()
                if not isinstance(data.get('action'), str):
                    raise ValueError('Действие не указано.')
                self.server.bridge.command.emit(data)
                self.json_response(HTTPStatus.ACCEPTED, {'ok': True})
            elif path == '/api/import-mp3':
                self.upload_mp3()
            else:
                self.json_response(HTTPStatus.NOT_FOUND, {'error': 'Действие недоступно.'})
        except (ValueError, OSError) as error:
            self.json_response(HTTPStatus.BAD_REQUEST, {'error': str(error)})

    def upload_mp3(self):
        if self.headers.get_content_type() not in ('application/octet-stream', 'audio/mpeg', 'audio/mp3'):
            raise ValueError('Ожидается файл MP3.')
        length = self.body_size(MAX_TRACK_BYTES)
        filename = unquote(self.headers.get('X-File-Name', 'Архив.mp3'))
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', Path(filename).stem).strip(' .')[:150]
        if Path(filename).suffix.lower() != '.mp3':
            raise ValueError('Выбери MP3-файл.')
        if not self.server.upload_slots.acquire(blocking=False):
            self.json_response(HTTPStatus.TOO_MANY_REQUESTS, {'error': 'Дождись текущего импорта.'})
            return
        try:
            viewer = unquote(self.headers.get('X-Viewer', '')).strip()[:100] or 'Вручную'
            with TemporaryDirectory(prefix='twitchtune-import-') as directory:
                safe_stem = stem or uuid.uuid4().hex
                if Path(safe_stem + '.mp3').is_reserved():
                    safe_stem = '_' + safe_stem
                source = Path(directory) / (safe_stem + '.mp3')
                with source.open('xb') as output:
                    remaining = length
                    while remaining:
                        data = self.rfile.read(min(remaining, 1024 * 1024))
                        if not data:
                            raise ValueError('Файл передан не полностью.')
                        output.write(data)
                        remaining -= len(data)
                bridge = self.server.bridge
                ident = import_mp3(bridge.main.store, self.server.profile / 'tracks', source, viewer,
                                   cancelled=lambda: bridge.main.closing)
            bridge.imported.emit(ident)
            self.json_response(HTTPStatus.CREATED, {'id': ident})
        finally:
            self.server.upload_slots.release()
