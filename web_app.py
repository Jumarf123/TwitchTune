"""Run the built React client and the existing local TwitchTune engine."""
from argparse import ArgumentParser
from pathlib import Path
import os
import sys
import threading
import webbrowser

from network_route import routed_network, run_network_worker

if __name__ == '__main__' and len(sys.argv) == 3 and sys.argv[1] == '--network-worker':
    sys.exit(run_network_worker(sys.argv[2]))

BUNDLE_ROOT = Path(__file__).resolve().parent
if getattr(sys, 'frozen', False):
    bundled_tools = BUNDLE_ROOT / 'ffmpeg'
    os.environ['PATH'] = str(bundled_tools) + os.pathsep + os.environ.get('PATH', '')

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from app import APP, APP_ICON
from desktop_runtime import acquire_lock
from web_bridge import WebBridge, WebMain
from web_server import LocalWebServer


def run():
    parser = ArgumentParser(description='TwitchTune Web')
    parser.add_argument('--port', type=int, default=0, help='Порт локального сервера')
    parser.add_argument('--no-browser', action='store_true', help='Вывести ссылку в консоль')
    parser.add_argument('--start-in-tray', action='store_true')
    parser.add_argument('--desktop', action='store_true', help='Обслуживать окно Electron')
    parser.add_argument('--static-dir', type=Path, help='Каталог собранного интерфейса')
    parser.add_argument('--url-file', type=Path, help='Записать ссылку запуска в локальный файл')
    parser.add_argument('--smoke-test', action='store_true', help='Проверочный запуск без автоподключений')
    options = parser.parse_args()
    files = options.static_dir or (BUNDLE_ROOT / 'web' / 'dist')
    if not (files / 'index.html').is_file():
        parser.exit(1, 'Веб-интерфейс не собран. Запусти build_web.bat.\n')
    APP.mkdir(parents=True, exist_ok=True)
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    application = QApplication([sys.argv[0]])
    application.setApplicationName('TwitchTune Web')
    application.setWindowIcon(QIcon(str(APP_ICON)))
    application.setQuitOnLastWindowClosed(False)
    try:
        instance_lock = acquire_lock(APP / 'runtime.lock')
    except BlockingIOError:
        message = 'TwitchTune уже использует этот профиль. Закрой запущенную копию.'
        if getattr(sys, 'frozen', False) and not options.no_browser:
            QMessageBox.information(None, 'TwitchTune Web', message)
        else:
            print(message, file=sys.stderr)
        return 1
    with routed_network(Path(__file__).resolve()) as network:
        main = WebMain(smoke_test=options.smoke_test)
        main.network_route = network
        main.desktop_executable = os.environ.get('TWITCHTUNE_DESKTOP_EXECUTABLE') if options.desktop else None
        bridge = WebBridge(application, main)
        with LocalWebServer(bridge, files, APP, options.port) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True, name='TwitchTune Web')
            thread.start()
            main.open_browser = lambda: webbrowser.open(server.launch_url)
            if options.url_file:
                options.url_file.write_text(server.launch_url, encoding='utf-8')
            if options.no_browser or options.desktop:
                if sys.stdout is not None:
                    print(server.launch_url, flush=True)
            elif not options.start_in_tray or main.background_tray is None:
                if not main.open_browser():
                    print(server.launch_url, flush=True)
            if main.background_tray and not options.desktop:
                main.background_tray.show()
            try:
                return application.exec()
            finally:
                server.shutdown()
                instance_lock.close()


if __name__ == '__main__':
    sys.exit(run())
