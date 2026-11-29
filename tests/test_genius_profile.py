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
