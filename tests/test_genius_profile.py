import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = """
import sys
from pathlib import Path
from PySide6.QtCore import QTimer, Qt, QUrl
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineCore import QWebEnginePage
from shiboken6 import delete
from web_verification import genius_profile

QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
app = QApplication([])
profile = genius_profile(Path(sys.argv[1]))
page = QWebEnginePage(profile)
store = profile.cookieStore()
writing = sys.argv[2] == 'write'
fixture = QNetworkCookie(b'tt-verification-fixture', b'local-test')
fixture.setPath('/')
fixture.setSecure(True)
found = []

def receive(cookie):
    if cookie.name() == fixture.name() and cookie.value() == fixture.value():
        found.append(True)
        QTimer.singleShot(650 if writing else 0, app.quit)

def loaded(ok):
    if ok and writing:
        store.setCookie(fixture, QUrl('https://genius.com/'))
    elif ok:
        profile.session_mirror.restore(store.loadAllCookies)

store.cookieAdded.connect(receive)
page.loadFinished.connect(loaded)
page.load(QUrl('about:blank'))
QTimer.singleShot(9000, app.quit)
app.exec()
profile.session_mirror.flush()
delete(page)
delete(profile)
sys.exit(0 if found else 1)
"""


class GeniusProfileTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows desktop profile')
    def test_session_cookie_survives_a_browser_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            for mode in ('write', 'read'):
                result = subprocess.run([sys.executable, '-c', SCRIPT, directory, mode],
                                        cwd=Path(__file__).resolve().parents[1],
                                        env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen',
                                             'QTWEBENGINE_CHROMIUM_FLAGS': '--disable-gpu'},
                                        capture_output=True, timeout=18)
                self.assertEqual(result.returncode, 0, mode + '\n' + result.stderr.decode(errors='replace'))


BROWSER_TEST = """
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication
from web_verification import GeniusPage, LyricsBrowser
from shiboken6 import delete

QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
app = QApplication([])
reader = LyricsBrowser(Path(sys.argv[1]), app)
for site in ('Genius','ReRuRa'):
    reader.profile(site).opened = True
seen = []
def fixture(page, target):
    seen.append((page.profile(),target.toString()))
    if '/api/' in target.path():
        html = '<pre>{"response":{"hits":[]}}</pre>'
    elif 'challenge' in target.path():
        html = '<title>Just a moment</title>'
    else:
        html = '<div class="lyrics">original text</div>'
    site_allowed = page.allowed
    page.allowed = lambda url: url.startswith('data:text/html') or site_allowed(url)
    page.setHtml(html, target)
GeniusPage.load = fixture

def worker():
    def read(site, url, params=None):
        return reader.fetch(site,url,params,lambda:False)
    assert read('Genius','https://example.com/song-lyrics') is None
    assert read('ReRuRa','https://www.google.com/search') is None
    assert json.loads(read('Genius','https://genius.com/api/search/song',{'q':'Song title'}))['response']['hits']==[]
    assert 'original text' in read('Genius','https://genius.com/song-lyrics')
    assert read('Genius','https://genius.com/challenge-lyrics') is None
    assert 'original text' in read('ReRuRa','https://rerura.com/')
with ThreadPoolExecutor(max_workers=1) as pool:
    task = pool.submit(worker)
    timer = QTimer()
    timer.timeout.connect(lambda: app.quit() if task.done() else None)
    timer.start(50)
    QTimer.singleShot(10000,app.quit)
    app.exec()
    task.result(timeout=1)
assert len(seen)==4 and 'q=Song+title' in seen[0][1]
assert seen[0][0] is seen[1][0] is reader.profile('Genius')
assert seen[-1][0] is reader.profile('ReRuRa')
delete(reader)
"""


class SessionReaderTests(unittest.TestCase):
    def test_worker_reuses_site_profile_and_rejects_challenge_pages(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            result = subprocess.run([sys.executable, '-c', BROWSER_TEST, directory],
                                    cwd=Path(__file__).resolve().parents[1],
                                    env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen',
                                         'QTWEBENGINE_CHROMIUM_FLAGS': '--disable-gpu'},
                                    capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
