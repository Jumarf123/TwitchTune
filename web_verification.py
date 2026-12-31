"""Let the operator complete Genius verification in an isolated browser session."""
from base64 import b64decode, b64encode
import json
import time
from concurrent.futures import Future, TimeoutError
from urllib.parse import urlsplit, urlencode
import re
import threading

from PySide6.QtCore import QDateTime, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QLabel, QMainWindow, QVBoxLayout, QWidget
from music_sessions import MAX_AGE, read_protected, write_protected
from lyrics_rerura import CHALLENGE, HOSTS as RERURA_HOSTS, rerura_host, rerura_record, rerura_url
from lyrics import LyricsError
from lyrics_sources import genius_result_matches, genius_url


def genius_page(url):
    parts = urlsplit(url)
    return parts.scheme == 'https' and parts.netloc in ('genius.com', 'www.genius.com')


GENIUS_EXTRACT = r"""
JSON.stringify((() => {
    let nodes = [...document.querySelectorAll('[data-lyrics-container="true"]')];
    if (!nodes.length) nodes = [...document.querySelectorAll('[class^="Lyrics__Container"], .lyrics')];
    const heading = document.querySelector('main h1, h1')?.innerText || '';
    const meta = document.querySelector('meta[property="og:title"]')?.content || document.title;
    const artists = [...document.querySelectorAll('a[href^="/artists/"]')]
        .slice(0, 20).map(link => link.innerText);
    const credit = meta.match(/^(.+?)\s+[–—]\s+/)?.[1] || '';
    return {title: heading + ' ' + meta, credits: [credit, ...artists].join(' '),
            text: nodes.map(node => node.innerText.trim()).filter(Boolean).join('\n\n').slice(0, 100000)};
})())
"""


class GeniusPage(QWebEnginePage):
    def __init__(self, profile, parent, allowed=genius_page):
        super().__init__(profile, parent)
        self.allowed = allowed

    def acceptNavigationRequest(self, url, kind, main_frame):
        return not main_frame or url.toString() == 'about:blank' or self.allowed(url.toString())


class GeniusCookieMirror(QObject):
    """Retain session cookies even when Chromium drops them during shutdown."""
    def __init__(self, profile, directory, hosts=('genius.com', 'www.genius.com'), file='genius.dpapi'):
        super().__init__(profile)
        self.store = profile.cookieStore()
        self.path = directory / file
        self.hosts = hosts
        self.cookies = self.read()
        self.pending = set(self.cookies)
        self.callbacks = []
        self.restoring = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(240)
        self.timer.timeout.connect(self.flush)
        self.store.cookieAdded.connect(self.add)
        self.store.cookieRemoved.connect(self.remove)

    def key(self, cookie):
        domain = cookie.domain().lower().lstrip('.')
        if domain in self.hosts:
            expires = cookie.expirationDate()
            if not expires.isValid() or expires > QDateTime.currentDateTimeUtc():
                return domain, cookie.path(), bytes(cookie.name())
        return None

    def read(self):
        try:
            data = read_protected(self.path)
            if not 0 <= time.time() - data['saved'] < MAX_AGE:
                return {}
            cookies = {}
            for item in data['cookies']:
                for cookie in QNetworkCookie.parseCookies(b64decode(item, validate=True)):
                    if key := self.key(cookie):
                        cookies[key] = cookie
            return cookies
        except (OSError, ValueError, TypeError, KeyError):
            return {}

    def add(self, cookie):
        if key := self.key(cookie):
            self.cookies[key] = QNetworkCookie(cookie)
            self.timer.start()
            self.pending.discard(key)
            if self.restoring and not self.pending:
                self.restored()

    def remove(self, cookie):
        key = cookie.domain().lower().lstrip('.'), cookie.path(), bytes(cookie.name())
        if key in self.cookies:
            del self.cookies[key]
            self.timer.start()

    def flush(self):
        if not self.timer.isActive() and not self.cookies and not self.path.is_file():
            return
        self.timer.stop()
        try:
            if self.cookies:
                records = [b64encode(bytes(cookie.toRawForm())).decode('ascii') for cookie in self.cookies.values()
                           if self.key(cookie)]
                write_protected(self.path, {'saved': time.time(), 'cookies': records})
            else:
                self.path.unlink(missing_ok=True)
        except (OSError, TypeError, ValueError):
            pass

    def restore(self, callback):
        if not self.pending:
            callback()
            return
        self.callbacks.append(callback)
        if self.restoring:
            return
        self.restoring = True
        for key in tuple(self.pending):
            self.store.setCookie(self.cookies[key], QUrl('https://' + key[0] + '/'))
        QTimer.singleShot(850, self.restored)

    def restored(self):
        self.restoring = False
        self.pending.clear()
        callbacks, self.callbacks = self.callbacks, []
        for callback in callbacks:
            callback()


def genius_profile(directory, parent=None):
    return lyrics_profile('Genius', directory, parent, ('genius.com', 'www.genius.com'))


def rerura_profile(directory, parent=None):
    return lyrics_profile('ReRuRa', directory, parent, RERURA_HOSTS)


def lyrics_profile(site, directory, parent, hosts):
    profile = QWebEngineProfile('TwitchTune' + site, parent)
    profile.setPersistentStoragePath(str(directory / 'storage'))
    profile.setCachePath(str(directory / 'cache'))
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
    profile.session_mirror = GeniusCookieMirror(profile, directory, hosts, site.lower() + '.dpapi')
    return profile


class LyricsBrowser(QObject):
    """Retry a blocked lookup in the operator's isolated site profile, on the Qt thread."""
    requested = Signal(object)

    def __init__(self, directory, parent):
        super().__init__(parent)
        self.directory = directory
        self.profiles = {}
        self.requested.connect(self.start, Qt.QueuedConnection)

    def profile(self, site):
        if site not in self.profiles:
            create = genius_profile if site == 'Genius' else rerura_profile
            self.profiles[site] = create(self.directory / (site.lower() + '-browser'), self)
        return self.profiles[site]

    def fetch(self, site, url, params, cancelled):
        if threading.current_thread() is threading.main_thread() or cancelled():
            return None
        if site == 'Genius':
            if not genius_page(url) or not (genius_url(url) or urlsplit(url).path in
                                            ('/api/search/song', '/api/search/lyric')):
                return None
        elif site != 'ReRuRa' or not rerura_host(url):
            return None
        if params:
            url += ('&' if '?' in url else '?') + urlencode(params)
        reply = Future()
        self.requested.emit((site, url, reply))
        end = time.monotonic() + 8
        while not cancelled() and time.monotonic() < end:
            try:
                return reply.result(timeout=.1)
            except TimeoutError:
                pass
        reply.cancel()
        return None

    @Slot(object)
    def start(self, job):
        site, url, reply = job
        if reply.done():
            return
        profile = self.profile(site)
        if not profile.session_mirror.cookies and not getattr(profile, 'opened', False):
            reply.set_result(None)
            return
        allowed = genius_page if site == 'Genius' else rerura_host
        api = site == 'Genius' and urlsplit(url).path.startswith('/api/')
        target = QUrl(url)
        page = GeniusPage(profile, self, allowed)
        page.setAudioMuted(True)
        timer = QTimer(page)
        deadline = time.monotonic() + 7.5
        finished = False

        def finish(body=None):
            nonlocal finished
            if finished:
                return
            finished = True
            timer.stop()
            page.deleteLater()
            if reply.set_running_or_notify_cancel():
                reply.set_result(body)

        def read(body):
            if finished:
                return
            if not body or len(body) > 3_000_000 or page.url() != target:
                return finish()
            if api:
                if not body.lstrip().startswith('{'):
                    return finish()
            elif (CHALLENGE.search(body[:30000]) or re.search(
                    r'_cf_chl_opt|<title>\s*(?:Just a moment|Attention Required|Captcha)', body, re.I)):
                return finish()
            finish(body)

        def loaded(ok):
            if finished:
                return
            if not ok or page.url() != target:
                return finish()
            if api:
                page.toPlainText(read)
            else:
                page.toHtml(read)

        def load():
            if not finished:
                page.loadFinished.connect(loaded)
                page.load(target)

        def warm(_):
            page.loadFinished.disconnect(warm)
            profile.session_mirror.restore(load)

        timer.timeout.connect(lambda: finish() if reply.cancelled() or time.monotonic() >= deadline else None)
        timer.start(150)
        if profile.session_mirror.pending:
            page.loadFinished.connect(warm)
            page.load(QUrl('about:blank'))
        else:
            load()


class GeniusVerification(QMainWindow):
    site = 'Genius'
    allowed = staticmethod(genius_page)

    def __init__(self, url, receive, profile, expected=None):
        super().__init__()
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.receive = receive
        self.expected = expected
        self.target = genius_url(url)
        self.reading = False
        self.closed = False
        self.mirror = profile.session_mirror
        self.setWindowTitle('BREDIKTUNE · ' + self.site)
        self.resize(980, 760)
        self.view = QWebEngineView(self)
        self.page = GeniusPage(profile, self.view, self.allowed)
        self.view.setPage(self.page)
        body = QWidget(self)
        layout = QVBoxLayout(body)
        hint = QLabel('Открой нужную песню. Если сайт запросит проверку, пройди её здесь. Сессия сохранится для следующих открытий.')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addWidget(self.view, 1)
        self.setCentralWidget(body)
        self.timer = QTimer(self)
        self.timer.setInterval(450)
        self.timer.timeout.connect(self.read)
        self.view.loadFinished.connect(lambda ok: self.read() if ok else None)
        def open_song():
            if not self.closed:
                self.view.load(QUrl(url))

        if self.mirror.pending:
            def warmed(_ok):
                self.view.loadFinished.disconnect(warmed)
                self.mirror.restore(open_song)

            self.view.loadFinished.connect(warmed)
            self.view.load(QUrl('about:blank'))
        else:
            open_song()
        self.timer.start()

    def read(self):
        url = self.view.url().toString()
        if self.closed or self.reading or not genius_url(url):
            return
        self.reading = True
        self.page.runJavaScript(GENIUS_EXTRACT, lambda value: self.finish_genius(url, value))

    def finish_genius(self, url, raw):
        self.reading = False
        if self.closed or not isinstance(raw, str):
            return
        try:
            data = json.loads(raw)
        except ValueError:
            return
        if not isinstance(data, dict):
            return
        if self.expected and not genius_result_matches(data.get('title') or '', data.get('credits') or '',
                                                       *self.expected, direct=genius_url(url) == self.target):
            return
        self.finish_read(url, data.get('text'))

    def finish_read(self, url, value):
        self.reading = False
        if not self.closed and self.isVisible() and url == self.view.url().toString() and isinstance(value, str) and value.strip():
            self.receive(url, value.strip())
            self.close()

    def closeEvent(self, event):
        self.closed = True
        self.timer.stop()
        self.mirror.flush()
        self.view.stop()
        super().closeEvent(event)


class ReruraVerification(GeniusVerification):
    site = 'ReRuRa'
    allowed = staticmethod(rerura_host)

    def __init__(self, url, receive, profile, artist, title):
        self.artist, self.title = artist, title
        super().__init__(url, receive, profile)

    def read(self):
        raw = self.view.url().toString()
        url = rerura_url(raw)
        if self.reading or not url:
            return
        self.reading = True

        def receive(html):
            self.reading = False
            if self.closed or raw != self.view.url().toString() or not isinstance(html, str):
                return
            try:
                record = rerura_record(url, html[:1_500_000], self.artist, self.title)
            except LyricsError:
                return
            if record:
                self.finish_read(raw, record['plainLyrics'])

        self.page.toHtml(receive)
