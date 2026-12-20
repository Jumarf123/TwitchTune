"""Open setup and OAuth pages as ordinary tabs of the preferred browser."""
import os
import re
import subprocess
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

PAGES = {
    'twitch': 'https://dev.twitch.tv/console/apps',
    'activate': 'https://www.twitch.tv/activate',
    'da': 'https://www.donationalerts.com/application/clients',
    'dx': 'https://donatex.gg/streamer/settings',
    'dx-help': 'https://donatex.gg/api-docs/authentication',
    'vk': 'https://vk.com/audio',
    'yandex': 'https://music.yandex.ru/',
    'gemini': 'https://aistudio.google.com/app/apikey',
    'tavily': 'https://app.tavily.com/home',
    'serper': 'https://serper.dev/api-key',
}

BROWSERS = {
    'chrome': ('Google/Chrome/Application/chrome.exe',),
    'edge': ('Microsoft/Edge/Application/msedge.exe',),
    'yandex': ('Yandex/YandexBrowser/Application/browser.exe',),
    'opera': ('Programs/Opera/launcher.exe', 'Programs/Opera/opera.exe', 'Opera/launcher.exe', 'Opera/opera.exe'),
    'firefox': ('Mozilla Firefox/firefox.exe',),
}


def setup_url(page, login=''):
    if page == 'chat' and re.fullmatch(r'[A-Za-z0-9_]+', login):
        return f'https://www.twitch.tv/popout/{login}/chat?popout='
    if page not in PAGES:
        raise ValueError('Сначала подключи Twitch или выбери страницу из списка.')
    return PAGES[page]


def launch_selected(url, browser):
    for variable in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        root = os.environ.get(variable)
        if not root:
            continue
        for relative in BROWSERS.get(browser, ()):
            exe = Path(root) / relative
            if exe.is_file():
                try:
                    subprocess.Popen([str(exe), url])
                    return True
                except OSError:
                    continue
    return False


def open_extensions(browser):
    if browser not in ('chrome', 'edge'):
        return False
    return launch_selected(browser + '://extensions/', browser)


def launch(url, browser='default'):
    if urlsplit(url).scheme != 'https' or not urlsplit(url).hostname:
        raise ValueError('Некорректная ссылка для входа.')
    return launch_selected(url, browser) or webbrowser.open(url, new=2)
