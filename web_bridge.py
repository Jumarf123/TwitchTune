"""Connect the React interface to the existing BREDIKTUNE runtime."""
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from urllib.parse import urlencode, urlsplit
import json
import logging
import re
import sqlite3
import threading
import time

from PySide6.QtCore import QObject, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtMultimedia import QMediaPlayer

from app import APP, Main, TELEGRAM_PAUSED
from core import save_config
from audio_visualizer import BANDS
from browser_session import SESSION_BROWSERS
from recording_identity import mp3_recording_hash, recording_keys
from lyrics import LyricsError, exact_match, lyric_search_title, normalized, plain_text, song_query
from codex_client import Codex, CodexError, EFFORTS
from lyrics_sources import GeniusVerificationRequired
from lyrics_transcript import empty_transcript, stamp, transcribe
from lyrics_auto import auto_lookup, web_candidate, generic_track_name, transcript_search_phrase, content_match, cached_match
from lyrics_gemini import MODELS, get_gemini_key, lyric_link, save_gemini_key, search_lyrics_links
from lyrics_index import PROVIDERS, get_index_key, indexed_links, save_index_key
from lyrics_rerura import ROOT as RERURA_URL, ReruraVerificationRequired
from media import recover_soundcloud_artist, soundcloud_lyrics
from lyrics_background import BackgroundLyrics, saved_reader
from ratings import checked_maximum, BEAT_CRITERIA, CRITERIA, beat_details, details
from source_metadata import yandex_reference
from yandex_direct import check_session
from web_dialogs import DialogProjection
from web_waveform import read_peaks
from web_spectrum import SpectrumFeed
from web_playback import WebPlayback
from release_version import VERSION

TRACK_KEYS = ('id', 'title', 'artist', 'track', 'viewer', 'source', 'duration', 'status',
              'rating', 'rating_scale', 'comment', 'album_id', 'album_position', 'error',
              'reward_title', 'vip_priority', 'reward_priority', 'donation_priority',
              'donation_provider', 'donation_amount', 'donation_currency', 'finished_at', 'rated_at')
THEMES = ('eclipse', 'violet', 'green', 'red', 'black')
SCENES = ('orbit', 'horizon', 'meter')
DEFAULT_THEME = 'eclipse'
DEFAULT_SCENE = 'meter'
OPT_IN = ('normalization', 'recovery', 'shareCards')
PAGES = {'queue': 0, 'profiles': 1, 'history': 2, 'settings': 3, 'albums': 4, 'telegram': 5, 'ranking': 2}


def track_view(row):
    if not row:
        return None
    display = {key: row.get(key) for key in TRACK_KEYS}
    url = row.get('url') or row.get('recording_url')
    if isinstance(url, str):
        try:
            parsed = urlsplit(url)
            if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password:
                display['sourceUrl'] = url
        except ValueError:
            pass
    if row['source'] == 'Яндекс Музыка':
        try:
            _, canonical = yandex_reference(row['url'])
        except ValueError:
            pass
        else:
            display['sourceUrl'] = canonical
            if row['title'] == row['url']:
                display['title'] = 'Трек Яндекс Музыки · ' + canonical.rsplit('/', 1)[-1]
    return display | {
        'cover': bool(row.get('cover_path')),
        'playable': bool(row.get('path')),
        'replacement': bool(row.get('replacement')),
        'review': beat_details(row) or details(row),
        'textDefault': row.get('submitted_lyrics') != '' or bool(row.get('manual_lyrics')),
        'lyricsStored': bool(row.get('manual_lyrics') or row.get('submitted_lyrics')),
    }


def lyrics_view(row, records, artist, title):
    selected = []
    for record in records:
        text = plain_text(record)
        instrumental = record.get('instrumental') is True
        if not text and not instrumental and not record.get('needsVerification'):
            continue
        source = record.get('source', 'LRCLIB')
        selected.append({
            'key': '|'.join(str(part or '') for part in (source, record.get('sourceUrl') or record.get('id'),
                                                          record.get('artistName'), record.get('trackName'))),
            'artistName': record.get('artistName', ''), 'trackName': record.get('trackName', ''),
            'albumName': record.get('albumName', ''), 'duration': record.get('duration', 0),
            'source': source, 'sourceUrl': record.get('sourceUrl', ''), 'plainLyrics': text,
            'instrumental': instrumental, 'cachedCopy': bool(record.get('cachedCopy')),
            'needsVerification': bool(record.get('needsVerification')),
            'descriptionFallback': bool(record.get('descriptionFallback')),
            'recommended': (source in ('Вручную', 'От зрителя', 'SoundCloud', 'Яндекс Музыка', 'VK Музыка')
                            or exact_match(record, artist, title, row.get('duration', 0))),
        })
    return selected


def merge_lyrics(*groups):
    result = {}
    for records in groups:
        for record in records:
            result.setdefault(record['key'], record)
    return list(result.values())


class WebMain(Main):
    def __init__(self, **options):
        self.open_browser = None
        self.web_runtime = True
        super().__init__(**options)
        self.playback = WebPlayback(self, APP / 'runtime')
        self.volume_save = QTimer(self)
        self.volume_save.setSingleShot(True)
        self.volume_save.setInterval(200)
        self.volume_save.timeout.connect(self.save_volume)

    def start_lyrics_lookup(self, row):
        # Auto is scheduled by the queue, not by the playback transport.
        self.lyrics_generation += 1
        self.lyrics_candidates = None
        self.description_button.setVisible(row.get('source') == 'SoundCloud')
        self.lyrics_button.setText('Текст песни')
        self.lyrics_button.setToolTip('Открыть текст песни')
        self.lyrics_button.setEnabled(True)

    def set_volume(self, value):
        if not hasattr(self, 'volume_save'):
            return super().set_volume(value)
        self.apply_volume(value)
        self.volume_save.start()

    def save_volume(self):
        self.volume_save.stop()
        save_config(APP, self.cfg)

    def play_row(self, row, *, restore=None):
        if not row or not row['path'] or row['source'] == 'Альбом' or row['id'] == self.current:
            self.playback.cancel()
            super().play_row(row)
            return
        play = super().play_row
        self.playback.open(row, lambda audio, autoplay: play(
            row, playback_path=audio.path, autoplay=autoplay, output_gain=audio.output_gain), restore)

    def play_album_at(self, album, index=0, *, restore=None):
        tracks = self.store.album_tracks(album)
        if not 0 <= index < len(tracks) or not all(row['path'] and Path(row['path']).is_file() for row in tracks):
            super().play_album_at(album, index)
            return
        play = super().play_album_at
        self.playback.open(tracks[index], lambda audio, autoplay: play(
            album, index, playback_path=audio.path, autoplay=autoplay, output_gain=audio.output_gain), restore)

    def toggle(self):
        if self.playback.preparing:
            self.playback.cancel()
        elif not self.playback.seek:
            super().toggle()

    def skip_current(self):
        self.playback.cancel()
        super().skip_current()

    def previous(self):
        self.playback.cancel()
        super().previous()

    def clear_current(self):
        self.playback.seek = None
        self.playback.restored = False
        self.playback.cancel()
        super().clear_current()

    def finish_deleted_request(self, row):
        self.playback.forget_draft(row['id'])
        super().finish_deleted_request(row)

    def closeEvent(self, event):
        if self.volume_save.isActive():
            self.save_volume()
        self.playback.checkpoint()
        if self.exit_requested or not self.background_tray or not self.cfg.get('telegram_keep_running') or self.smoke_test:
            self.playback.cancel()
        super().closeEvent(event)

    def restore_from_tray(self):
        if self.open_browser:
            self.open_browser()


class WebBridge(QObject):
    command = Signal(object)
    imported = Signal(str)

    def __init__(self, application, main):
        super().__init__()
        self.main = main
        self.command.connect(self.dispatch, Qt.QueuedConnection)
        self.imported.connect(self.on_import, Qt.QueuedConnection)
        self.music_panels = {'vk': main.vk_settings, 'yandex': main.yandex_settings_box}
        self.projection = DialogProjection({main.desktop_appearance, main.palette_options, main.binary_updates,
                                            main.donation_settings, main.extension_settings, *self.music_panels.values()})
        application.installEventFilter(self.projection)
        self.page = 'queue'
        self.album_id = None
        self.profile_key = None
        start = main.cfg.get('web_stream_start')
        if not isinstance(start, (int, float)) or not 0 < start <= time.time():
            start = time.time()
            main.cfg['web_stream_start'] = start
            save_config(APP, main.cfg)
        self.stream_start = start
        self.yandex_checking = None
        self.waveforms = OrderedDict()
        self.waveform_job = None
        self.spectrum_feed = SpectrumFeed(BANDS)
        main.audio_waves.levelsChanged.connect(self.publish_spectrum)
        main.audio.volumeChanged.connect(self.publish_spectrum)
        main.audio.mutedChanged.connect(self.publish_spectrum)
        self.feedback = None
        self.lyrics = None
        self.codex = Codex(APP)
        self.transcript_job = {}
        self.transcript_stop = threading.Event()
        application.aboutToQuit.connect(self.codex.close)
        self.lyrics_revision = 0
        self.background = BackgroundLyrics(main, APP, lyrics_view, self.background_finished)
        self.verification = None
        from web_verification import LyricsBrowser
        self.lyrics_browser = LyricsBrowser(APP / 'runtime', self)
        main.lyrics_resolver.genius.browser_fetch = self.lyrics_browser.fetch
        main.lyrics_resolver.rerura.browser_fetch = self.lyrics_browser.fetch
        self.prompted_sites = set()
        self.gemini_configured = bool(get_gemini_key())
        self.index_configured = {provider: bool(get_index_key(provider)) for provider in PROVIDERS}
        application.aboutToQuit.connect(self.close_verification)
        self.state = {}
        self.revision = 0
        self.publication = ('"0"', b'{}')
        self.library_key = None
        self.library_state = {}
        self.transport_revision = 0
        self.timer = QTimer(self)
        self.timer.setInterval(400)
        self.timer.timeout.connect(self.background_tick)
        self.timer.timeout.connect(self.publish)
        self.timer.start()
        main.playback.restore()
        self.background_tick()
        self.publish()
        QTimer.singleShot(0, self.backfill_recordings)

    def background_tick(self):
        if not self.main.closing:
            self.background.pump(self.lyrics and self.lyrics['id'])

    def background_finished(self, row):
        if self.lyrics and self.lyrics['id'] == row['id']:
            self.open_lyrics(row)
        self.publish()

    def visible_transcript_job(self):
        if self.lyrics:
            ident = self.lyrics['id']
            background = self.background.visible_job(ident)
            if background:
                return background
        return self.transcript_job

    def backfill_recordings(self):
        if not self.main.closing:
            self.main.run_async(lambda: self.main.store.backfill_recording_hashes(mp3_recording_hash),
                                lambda _: self.publish())

    def publish_spectrum(self, *_):
        wave = self.main.audio_waves
        audible = wave.playing and not self.main.audio.isMuted() and self.main.audio.volume() > 0
        self.spectrum_feed.publish(wave.levels if audible else (0.,) * BANDS)

    def publish(self):
        if self.main.closing:
            return
        try:
            state = self.snapshot()
            if state != self.state:
                payload = json.dumps(state, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                self.state = state
                self.revision += 1
                self.publication = (f'"{self.revision}"', payload)
        except Exception:
            logging.exception('Не удалось обновить данные веб-интерфейса')

    def snapshot(self):
        main, store = self.main, self.main.store
        row = store.get(main.playing_track_id()) if main.current else None
        current = track_view(row)
        waveform = self.waveform_for(row)
        settings = main.settings_scroll.widget() if self.page == 'settings' else None
        controls, dialog = self.projection.snapshot(settings)
        donations = self.projection.widget(main.donation_settings, root=True) if settings else None
        extension = self.projection.widget(main.extension_settings, root=True) if settings else None
        updates = self.projection.widget(main.binary_updates, root=True) if settings else None
        music = {key: self.projection.widget(panel, root=True) for key, panel in self.music_panels.items()} if settings else None
        telegram = None
        if self.page == 'telegram' and not TELEGRAM_PAUSED:
            telegram = self.projection.widget(main.tabs.widget(5), root=True)
        album = None
        if self.album_id or (self.page == 'albums' and main.albums_panel.album_id):
            ident = self.album_id or main.albums_panel.album_id
            request = store.album_request(ident)
            if request:
                album = {'id': ident, 'request': track_view(request),
                         'tracks': [track_view(row) for row in store.album_tracks(ident)]}
        prefs = main.cfg.get('web_preferences') or {}
        theme = prefs.get('theme', DEFAULT_THEME)
        motion = prefs.get('motion', 'soft')
        scene = prefs.get('scene', DEFAULT_SCENE)
        return {
            'ranking': {'streamStart': self.stream_start},
            'desktop': {'keepRunning': bool(main.cfg.get('telegram_keep_running')), 'version': VERSION,
                        'updateAvailable': bool(main.binary_updates.manifest)},
            'yandex': {'mode': main.cfg.get('yandex_auth', ''), 'checking': self.yandex_checking,
                       'sources': dict(SESSION_BROWSERS, cookies='Файл cookies.txt')},
            **self.library_view(),
            'album': album,
            'selected': track_view(main.selected()),
            'now': current, 'currentId': main.current, 'albumIndex': getattr(main, 'album_track_index', 0),
            'player': {
                'playing': main.player.playbackState() == QMediaPlayer.PlayingState,
                'preparing': bool(main.playback.preparing),
                'restored': main.playback.restored,
                'ended': main.track_ended,
                'preparationError': main.playback.error,
                'position': main.player.position(), 'duration': main.player.duration(),
                'transportRevision': self.transport_revision,
                'volume': main.volume.value(), 'message': main.now_viewer.text() if not current else '',
                'levels': [round(level, 3) for level in main.audio_waves.levels],
                'waveform': waveform,
                'lyricsLabel': main.lyrics_button.text(), 'lyricsStatus': main.lyrics_button.toolTip(),
            },
            'twitch': {
                'status': main.status.text(), 'connected': main.twitch_rewards_connected,
                'connecting': not main.login.isEnabled(),
                'login': (main.client.user or {}).get('login', '') if main.client else '',
                'code': getattr(main, 'device_code', '') if not main.login.isEnabled() else '',
                'hasId': bool(main.cfg.get('client_id')),
                'rewards': [main.rewards.itemText(i) for i in range(main.rewards.count())],
                'rewardIndex': main.rewards.currentIndex(), 'hasRewards': main.rewards.isEnabled(),
                'canRefresh': main.reward_refresh_button.isEnabled(),
                'canConfigure': main.reward_settings_button.isEnabled(),
            },
            'log': main.log.toPlainText().splitlines()[-120:],
            'settings': controls, 'extensionSettings': extension, 'donationSettings': donations, 'musicSettings': music, 'updates': updates,
            'dialog': dialog, 'telegram': telegram, 'telegramPaused': TELEGRAM_PAUSED,
            'network': {'ruRunning': bool(getattr(main, 'network_route', None) and main.network_route.running)},
            'gemini': {'configured': self.gemini_configured, 'models': MODELS},
            'lyricsIndex': self.index_configured,
            'preferences': {'maximum': prefs.get('maximum', 69), 'setupStep': prefs.get('setupStep', 0),
                            'browser': prefs.get('browser', 'default'), 'theme': theme if theme in THEMES else DEFAULT_THEME,
                            'motion': motion if motion in ('soft', 'static', 'off') else 'soft',
                            'scene': scene if scene in SCENES else DEFAULT_SCENE,
                            'beat': prefs.get('beat', True) is not False,
                            'autoLyrics': prefs.get('autoLyrics', True) is not False,
                            **{key: prefs.get(key) is True for key in OPT_IN}},
            'drafts': dict(main.playback.drafts),
            'criteria': {'track': CRITERIA, 'beat': BEAT_CRITERIA},
            'feedback': self.feedback, 'lyrics': ({k: v for k, v in self.lyrics.items() if k not in ('audioStamp', 'autoAudio', 'checkedCredits')} if self.lyrics else None),
            'transcriptJob': self.visible_transcript_job(),
            'autoLyrics': dict(self.background.states),
            'reviewPage': 'history' if main.tabs.currentIndex() == 2 else 'queue',
            'closing': main.closing,
        }

    def library_view(self):
        store = self.main.store
        with store.lock:
            key = store.db.total_changes, self.profile_key
            if self.library_key != key:
                self.library_state = self.read_library(store)
                self.library_key = key
        return self.library_state

    def read_library(self, store):
        albums = []
        for item in store.albums():
            album_view = {key: item[key] for key in ('id', 'title', 'artist', 'year', 'source', 'tracks', 'downloaded')}
            request = store.album_request(item['id'])
            album_view['artwork'] = track_view(request) if request and request.get('cover_path') else None
            albums.append(album_view)
        active_rows, history_rows = store.rows('active'), store.rows('history')
        listened = store.listened_recordings()
        heard_ids = {item['id'] for item in listened}
        heard_keys = {key for item in listened for key in recording_keys(item)}

        def active_track(item):
            entry = track_view(item)
            entry['heardBefore'] = item['id'] in heard_ids or not heard_keys.isdisjoint(recording_keys(item))
            return entry

        return {
            'queue': [active_track(row) for row in active_rows],
            'history': [track_view(row) for row in history_rows],
            'profiles': store.profiles(),
            'profileTracks': [track_view(row) for row in store.viewer_tracks(self.profile_key)] if self.profile_key else [],
            'albums': albums,
        }

    def waveform_for(self, row):
        if not row or not row.get('path'):
            return []
        path = Path(row['path'])
        try:
            stat = path.stat()
        except OSError:
            return []
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        if key in self.waveforms:
            self.waveforms.move_to_end(key)
            return self.waveforms[key]
        if self.waveform_job is None:
            self.waveform_job = key

            def finish(peaks):
                self.waveform_job = None
                self.waveforms[key] = peaks
                while len(self.waveforms) > 16:
                    self.waveforms.popitem(last=False)
                self.publish()

            self.main.run_async(lambda: read_peaks(path), finish, lambda _: finish([]))
        return []

    def cover_path(self, ident):
        row = self.main.store.get(ident)
        if row and row['cover_path']:
            return row['cover_path']
        return None

    def notify(self, message, kind='success'):
        previous = self.feedback['id'] if self.feedback else 0
        self.feedback = {'id': previous + 1, 'text': str(message), 'kind': kind}

    @Slot(str)
    def on_import(self, ident):
        self.main.refresh()
        self.main.select_track(ident)
        self.notify('MP3 добавлен в очередь')
        self.publish()

    def select(self, ident):
        row = self.main.store.get(ident) if isinstance(ident, str) else None
        if not row:
            raise ValueError('Заявка не найдена.')
        if not row['album_position']:
            self.main.select_track(ident)
        return row

    @Slot(object)
    def dispatch(self, data):
        if self.main.closing:
            return
        try:
            self.execute(data['action'], data)
        except (ValueError, TypeError, KeyError, IndexError, LyricsError) as exc:
            self.notify(exc, 'error')
        except Exception:
            logging.exception('Ошибка команды BREDIKTUNE Web')
            self.notify('Не удалось выполнить действие. Подробности в консоли BREDIKTUNE.', 'error')
        self.publish()

    def execute(self, action, data):
        main = self.main
        ident = data.get('id')
        direct = {'toggle': main.toggle, 'next': main.skip_current, 'previous': main.previous,
                  'connect': main.connect_twitch, 'rewards': main.configure_rewards,
                  'reward-create': main.create_twitch_reward,
                  'reward-refresh': lambda: main.refresh_reward_catalog(manual=True),
                  'quit': main.exit_application}
        if action == 'control':
            self.projection.handle(ident, data.get('op'), data.get('value'))
        elif action == 'page':
            page = data.get('page')
            if page not in PAGES or page == 'telegram' and TELEGRAM_PAUSED:
                raise ValueError('Раздел недоступен.')
            self.page = page
            main.tabs.setCurrentIndex(PAGES[page])
        elif self.projection.active() and action != 'quit':
            raise ValueError('Сначала закрой открытый диалог.')
        elif action in direct:
            direct[action]()
        elif action == 'add':
            main.viewer.setText(str(data.get('viewer', ''))[:100])
            main.url.setText(str(data.get('url', ''))[:4096])
            main.add_manual()
        elif action == 'select':
            self.select(ident)
        elif action == 'move':
            main.store.move(ident, data.get('delta'), anchor=data.get('anchor'), after=data.get('after', False))
            main.refresh()
        elif action in ('play', 'find', 'retry', 'finish', 'delete', 'restore'):
            row = self.select(ident)
            actions = {'play': lambda: main.play_row(row), 'find': main.find_version,
                       'retry': main.retry_selected, 'finish': main.skip_selected,
                       'delete': lambda: main.confirm_delete_request(row), 'restore': main.restore_history}
            if action in ('find', 'retry', 'finish') and row['status'] in ('Прослушано', 'Пропущено'):
                raise ValueError('Действие доступно для активной заявки.')
            actions[action]()
        elif action == 'rate':
            self.save_rating(self.select(ident), data)
        elif action == 'draft':
            main.playback.remember_draft(ident, data.get('draft'))
        elif action == 'new-stream':
            self.stream_start = time.time()
            main.cfg['web_stream_start'] = self.stream_start
            save_config(APP, main.cfg)
            self.notify('Новый стрим начат')
        elif action == 'yandex-retry':
            self.retry_yandex(ident, data.get('mode'))
        elif action == 'reward-select' and main.rewards.isEnabled():
            index = int(data['index'])
            if not 0 <= index < main.rewards.count():
                raise ValueError('Награда недоступна.')
            main.rewards.setCurrentIndex(index)
            main.choose_reward(index)
        elif action == 'seek' and main.current:
            if data.get('trackId') and main.playing_track_id() != data['trackId']:
                return
            self.transport_revision += 1
            position = max(0, min(main.player.duration(), int(data['position'])))
            main.player.setPosition(position)
            main.playback.checkpoint(position)
        elif action == 'volume':
            value = max(0, min(100, int(data['value'])))
            if main.volume.value() != value:
                main.volume.setValue(value)
        elif action == 'setup-link':
            from browser_links import setup_url
            login = (main.client.user or {}).get('login', '') if main.client else ''
            if not main.open_browser_page(setup_url(data.get('page'), login)):
                raise ValueError('Не удалось открыть браузер. Проверь браузер по умолчанию в Windows.')
        elif action == 'setup-id':
            import re
            value = str(data.get('clientId', '')).strip()
            if not main.login.isEnabled() or not re.fullmatch(r'[A-Za-z0-9]{8,80}', value):
                raise ValueError('Проверь Client ID в консоли Twitch.')
            main.cfg['client_id'] = value
            save_config(APP, main.cfg)
            main.connect_twitch(force=True)
        elif action == 'prefs':
            self.save_preferences(data)
        elif action == 'gemini-key':
            key = data.get('key')
            if data.get('remove') is True:
                self.gemini_configured = save_gemini_key('')
            elif isinstance(key, str) and key.strip():
                self.gemini_configured = save_gemini_key(key)
            else:
                raise ValueError('Вставь ключ Gemini.')
            self.notify('Ключ Gemini сохранён' if self.gemini_configured else 'Ключ Gemini удалён')
        elif action == 'lyrics-index-key':
            provider = data.get('provider')
            key = data.get('key')
            if not isinstance(provider, str) or provider not in PROVIDERS:
                raise ValueError('Выбери Tavily или Serper.')
            removing = data.get('remove') is True
            if not removing and (not isinstance(key, str) or not key.strip()):
                raise ValueError('Вставь ключ ' + PROVIDERS[provider] + '.')
            self.index_configured[provider] = save_index_key(provider, '' if removing else key)
            self.notify(f'Ключ {PROVIDERS[provider]} ' + ('удалён' if removing else 'сохранён'))
        elif action == 'profile':
            self.profile_key = str(ident)[:240]
        elif action == 'vip':
            self.change_vip(data)
        elif action.startswith('album-'):
            self.album_action(action, ident, data)
        elif action == 'description':
            main.show_soundcloud_description(main.store.get(ident))
        elif action.startswith('lyrics-'):
            self.lyrics_action(action, ident, data)
        else:
            raise ValueError('Действие недоступно.')

    def retry_yandex(self, ident, mode):
        main = self.main
        row = main.store.get(ident) if isinstance(ident, str) else None
        if not row or row['source'] != 'Яндекс Музыка' or row['status'] not in ('Ошибка Яндекса', 'Нужен вход Яндекс'):
            raise ValueError('Выбери заявку Яндекс Музыки с ошибкой загрузки.')
        if self.yandex_checking:
            raise ValueError('Проверка входа Яндекса уже выполняется.')
        if mode not in (*SESSION_BROWSERS, 'cookies'):
            raise ValueError('Выбери источник входа Яндекса.')
        main.yandex_auth.setCurrentIndex(main.yandex_auth.findData(mode))
        settings = main.service_settings()
        generation = main.yandex_session_generation
        self.yandex_checking = ident

        def finish(error=''):
            self.yandex_checking = None
            if error:
                self.notify(error, 'error')
            elif generation != main.yandex_session_generation:
                self.notify('Источник входа изменился. Повтори проверку.')
            else:
                current = main.store.get(ident)
                if current and current['status'] in ('Ошибка Яндекса', 'Нужен вход Яндекс'):
                    main.retry_request(current)
                    self.notify('Вход найден. Повторяем загрузку Яндекса.')
            self.publish()

        main.run_async(lambda: check_session(settings), lambda _: finish(), finish)

    def save_rating(self, row, data):
        maximum = (self.main.cfg.get('web_preferences') or {}).get('maximum', 69)
        scores, comment = data.get('scores'), str(data.get('comment', ''))
        if not isinstance(scores, dict):
            raise ValueError('Заполни включённые критерии.')
        if data.get('mode') == 'beat':
            prefs = self.main.cfg.get('web_preferences') or {}
            if prefs.get('beat') is False:
                raise ValueError('Оценка битов отключена в настройках.')
            total = self.main.store.rate_beat(row['id'], scores, comment, maximum)
        else:
            total = self.main.store.rate_criteria(row['id'], scores, data.get('textEnabled', True), comment, maximum)
        self.main.playback.forget_draft(row['id'])
        self.main.flush_twitch_completions()
        self.main.refresh()
        self.main.load_rating()
        self.main.log.appendPlainText(f"Сохранено: {row['viewer']} · {total}/{maximum}")
        self.notify(f'Оценка сохранена · {total}/{maximum}')

    def save_preferences(self, data):
        previous = self.main.cfg.get('web_preferences') or {}
        current = dict(previous)
        for key, choices in [('theme', THEMES), ('motion', ('soft', 'static', 'off')), ('scene', SCENES)]:
            if key in data:
                if data[key] not in choices:
                    raise ValueError('Значение настройки недоступно.')
                current[key] = data[key]
        if 'maximum' in data:
            current['maximum'] = checked_maximum(data['maximum'])
        if 'setupStep' in data:
            if type(data['setupStep']) is not int or not 0 <= data['setupStep'] <= 8:
                raise ValueError('Неизвестный шаг настройки.')
            current['setupStep'] = data['setupStep']
        if 'browser' in data:
            if data['browser'] not in ('default', *SESSION_BROWSERS):
                raise ValueError('Неизвестный браузер.')
            current['browser'] = data['browser']
            if not self.main.cfg.get('bridge_browser'):
                picker = self.main.browser_picker
                index = picker.findData(data['browser'])
                if index >= 0:
                    picker.setCurrentIndex(index)
        for key in ('beat', 'autoLyrics', *OPT_IN):
            if key in data:
                if type(data[key]) is not bool:
                    raise ValueError('Значение настройки недоступно.')
                current[key] = data[key]
        self.main.cfg['web_preferences'] = current
        save_config(APP, self.main.cfg)
        self.main.playback.preferences_changed(previous)
        if 'autoLyrics' in data:
            self.background_tick()

    def change_vip(self, data):
        store = self.main.store
        mode = data.get('mode')
        if mode == 'nickname':
            store.grant_vip(str(data.get('nickname', ''))[:100])
        elif data.get('id') and mode in ('grant', 'remove', 'reset'):
            store.set_vip(data['id'], mode != 'remove', reset=mode in ('grant', 'reset'))
        else:
            raise ValueError('Выбери зрителя.')
        self.main.refresh()
        self.notify('VIP обновлён')

    def album_action(self, action, ident, data):
        main = self.main
        if action == 'album-import':
            main.import_album(str(data.get('url', ''))[:4096])
            return
        if action == 'album-back':
            self.album_id = None
            main.albums_panel.album_id = None
            return
        row = main.store.album_request(ident) if isinstance(ident, str) else None
        if not row:
            raise ValueError('Альбом не найден.')
        self.album_id = ident
        if action == 'album-open':
            main.review_album(ident)
        elif action == 'album-play':
            main.play_album_at(ident, max(0, int(data.get('index', 0))))
        elif action == 'album-retry':
            main.retry_album(ident)
        elif action == 'album-folder':
            folder = Path(row.get('album_folder') or '')
            if folder.is_dir() and row.get('album_folder'):
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        elif action == 'album-delete':
            main.delete_album(ident)

    def lyrics_action(self, action, ident, data):
        row = self.main.store.get(ident) if isinstance(ident, str) else None
        if not row:
            raise ValueError('Запись не найдена.')
        background = getattr(self, 'background', None)
        if background and action in ('lyrics-search', 'lyrics-save', 'lyrics-select', 'lyrics-ai',
                                     'lyrics-verify', 'lyrics-ai-open', 'lyrics-transcribe',
                                     'lyrics-transcribe-stop', 'lyrics-auto', 'lyrics-online-use'):
            background.refresh()
            if action == 'lyrics-auto' and background.states.get(ident) in ('queued', 'searching'):
                background.pump(ident)
                return
            failure = background.failures.get(ident)
            if failure and action == 'lyrics-transcribe' and not self.transcript_job.get('busy'):
                self.transcript_job = dict(id=ident, action=failure.get('action'))
            background.stop(ident)
        if (getattr(self, 'transcript_job', {}).get('auto') and self.transcript_job.get('busy')
                and action in ('lyrics-close', 'lyrics-open', 'lyrics-search', 'lyrics-save', 'lyrics-select',
                               'lyrics-ai', 'lyrics-verify', 'lyrics-transcribe-stop')
                and (action == 'lyrics-open' or self.transcript_job['id'] == ident)):
            self.transcript_stop.set()
            self.transcript_job = {}
        if action == 'lyrics-close':
            if self.lyrics and self.lyrics['id'] == ident:
                reading = data.get('reading')
                if isinstance(reading, dict):
                    size, offset = reading.get('fontSize'), reading.get('scrollTop')
                    key = reading.get('key')
                    self.lyrics['reading'] = {
                        'fontSize': max(12, min(24, size)) if type(size) is int else 16,
                        'scrollTop': max(0, min(5_000_000, offset)) if type(offset) is int else 0,
                        'key': key if any(record['key'] == key for record in self.lyrics['records']) else '',
                    }
                self.remember_lyrics()
                self.lyrics = None
                self.close_verification()
        elif action == 'lyrics-auto':
            self.start_auto(row)
        elif action == 'lyrics-online-use':
            self.use_online_lyrics(row)
        elif action == 'lyrics-transcribe':
            self.start_transcript(row, data.get('mode', 'start'), data.get('operation'), data.get('start'),
                                  'medium')
        elif action == 'lyrics-transcribe-stop':
            if self.transcript_job.get('id') == ident:
                self.transcript_stop.set()
        elif action == 'lyrics-select':
            key = data.get('key')
            if (self.lyrics and self.lyrics['id'] == ident
                    and any(record['key'] == key for record in self.lyrics['records'])):
                self.lyrics['preferred'] = key
                self.remember_lyrics()
        elif action == 'lyrics-save':
            value = str(data.get('text', '')).strip()
            if len(value) > 100000:
                raise ValueError('Текст длиннее 100 000 символов.')
            self.main.store.update(ident, manual_lyrics=value or None)
            if self.main.playing_track_id() == ident:
                self.main.start_lyrics_lookup(self.main.store.get(ident))
            self.notify('Текст сохранён' if value else 'Ручной текст удалён')
            self.open_lyrics(self.main.store.get(ident))
            if value:
                self.lyrics['preferred'] = next(
                    record['key'] for record in self.lyrics['records'] if record['source'] == 'Вручную')
            self.remember_lyrics()
        elif action == 'lyrics-open':
            self.open_lyrics(row)
            if background:
                background.pump(ident)
        elif action == 'lyrics-search':
            if not self.lyrics or self.lyrics['id'] != ident:
                self.open_lyrics(row)
            self.search_ai_lyrics(row, data)
        elif action == 'lyrics-verify':
            self.open_lyrics_site(row, data)
        elif action == 'lyrics-ai':
            self.search_ai_lyrics(row, data)
        elif action == 'lyrics-ai-open':
            choices = (self.lyrics.get('ai') or {}).get('choices', []) if self.lyrics and self.lyrics['id'] == ident else []
            choice = next((choice for choice in choices if choice['url'] == data.get('url')), None)
            if not choice:
                raise ValueError('Этой ссылки нет среди результатов поиска.')
            self.load_ai_lyrics(row, choice)
        else:
            raise ValueError('Действие недоступно.')

    def start_auto(self, row):
        ident = row['id']
        if not self.lyrics or self.lyrics['id'] != ident or self.transcript_job.get('busy'):
            return
        self.close_verification()
        self.transcript_stop.set()
        stop = self.transcript_stop = threading.Event()
        revision = self.next_lyrics_revision()
        self.lyrics = dict(self.lyrics, generation=revision, loading=False, error='', ai=None,
                           siteSearch='', siteRequest=None, verificationSites={},
                           records=[r for r in self.lyrics['records'] if not r.get('needsVerification')])
        audio = stamp(row)
        self.transcript_job = dict(id=ident, auto=True, busy=True, message='Auto · Проверяем Genius и ReRuRa…')

        def active():
            return (self.transcript_stop is stop and not stop.is_set() and not self.main.closing
                    and self.transcript_job.get('busy') and self.lyrics and self.lyrics['id'] == ident
                    and self.lyrics['generation'] == revision)

        def preview(data):
            if active():
                self.transcript_job = dict(self.transcript_job, message='Auto · ' + data[0],
                                           preview=data[1] or self.transcript_job.get('preview'))

        def progress(message, parts):
            self.main.incoming.emit('callback', (preview, (message, parts)))

        def finish(outcome):
            if not active():
                return
            current = self.main.store.get(ident)
            self.transcript_job = dict(id=ident, auto=True, completed=revision)
            if (not current or (audio and stamp(current) != audio) or current.get('url') != row.get('url')
                    or (song_query(row)[0] and song_query(current) != song_query(row))):
                self.transcript_job.update(error='Запись изменилась. Запусти Auto ещё раз.')
            elif 'record' in outcome:
                record = outcome['record']
                artist, title = song_query(row)
                self.use_lyrics(row, record, record.get('artistName') or artist, record.get('trackName') or title)
                self.transcript_job['online'] = dict(used=self.lyrics['preferred'], searching=False)
                self.notify('Текст найден · ' + record.get('source', 'LRCLIB'))
            elif 'result' in outcome:
                result = outcome['result']
                prior = self.lyrics.get('transcript')
                if prior and self.lyrics.get('audioStamp') == audio:
                    result['previous'] = {k:v for k,v in prior.items() if k != 'previous'}
                self.lyrics = dict(self.lyrics, transcript=result, audioStamp=audio)
                self.remember_lyrics()
            else:
                self.lyrics['verificationSites'] = outcome.get('sites', {})
                self.transcript_job.update(error=outcome['error'], action=outcome.get('action'))
            self.publish()

        candidate = cached_match(row, self.lyrics['records'])
        if candidate:
            finish(dict(record=candidate))
            return
        prior_text = self.lyrics.get('transcript')
        phrase = transcript_search_phrase(prior_text)
        def work():
            return auto_lookup(APP, self.main.lyrics_resolver, self.main.store, row, audio, progress,
                               lambda: stop.is_set() or self.main.closing, saved_phrase=phrase, saved_transcript=prior_text)
        self.main.run_async(work, finish, lambda _: finish(dict(error='Поиск прервался. Повтори попытку.')))

    def start_transcript(self, row, mode, operation, selected, effort):
        ident = row['id']
        if not self.lyrics or self.lyrics['id'] != ident or self.transcript_job.get('busy'):
            return
        if operation not in (None, 'improve', 'undo'):
            raise ValueError('Неизвестное действие с текстом.')
        if effort not in EFFORTS:
            raise ValueError('Неизвестный режим Codex.')
        if mode != 'start' and (mode not in ('login', 'install', 'update')
                or self.transcript_job.get('id') != ident or self.transcript_job.get('action') != mode):
            raise ValueError('Открой ИИ-текст ещё раз.')
        source = stamp(row)
        if not source:
            self.transcript_job = dict(id=ident, error='Сначала загрузи трек в очередь.')
            return
        saved = self.lyrics.get('transcript') if operation in ('improve', 'undo') else None
        if operation in ('improve', 'undo') and (not saved or self.lyrics.get('audioStamp') != source):
            self.transcript_job = dict(id=ident, error='Трек изменился. Открой текст заново.')
            return
        self.transcript_stop.set()
        stop = self.transcript_stop = threading.Event()
        by_content = generic_track_name(row) or not song_query(row)[0]
        deadline = time.monotonic() + 55

        web_found = threading.Event()
        by_words = False
        active_searches = 0

        def expired():
            return stop.is_set() or self.main.closing or time.monotonic() >= deadline

        def search_stopped():
            return web_found.is_set() or expired()

        def native_work(phrase):
            resolver = self.main.lyrics_resolver
            artist, title = song_query(row)
            duration = row.get('duration') or 0
            if phrase:
                try:
                    records = resolver.genius.search_excerpt(phrase, cancelled=search_stopped)
                except GeniusVerificationRequired:
                    return None
                matches = [r for r in records if content_match(r, phrase)
                           and (not duration or not r.get('duration') or abs(r['duration']-duration) <= 5)]
                if len(matches) == 1 and not expired():
                    match = matches[0]
                    return lyrics_view(row, matches, match['artistName'], match['trackName'])[0]
                return None
            queries = [(artist, title)]
            if not row.get('artist') and artist:
                queries.append((title, artist))
            for performer, name in queries:
                if search_stopped():
                    break
                try:
                    records = resolver.search_sources(performer, name, duration, row=row,
                        cancelled=search_stopped)
                except LyricsError:
                    continue
                for record in records:
                    if (not expired() and plain_text(record) and not record.get('descriptionFallback')
                            and exact_match(record, performer, name, duration)):
                        return lyrics_view(row, [record], performer, name)[0]
            return None

        def online_work(phrase):
            artist, title = song_query(row)
            def web():
                result = web_candidate(APP, self.main.lyrics_resolver, artist, title, search_stopped,
                                       row=row, phrase=phrase)
                if result and not search_stopped():
                    return lyrics_view(row, [result], artist, title)[0]
            pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='transcript-search')
            try:
                pending = {pool.submit(native_work, phrase), pool.submit(web)}
                while pending and not search_stopped():
                    done, pending = wait(pending, timeout=.1, return_when=FIRST_COMPLETED)
                    for task in done:
                        if not task.exception() and (found := task.result()):
                            web_found.set()
                            return found
            finally:
                pool.shutdown(wait=False, cancel_futures=True)

        def online_done(found):
            nonlocal active_searches
            active_searches -= 1
            if not found and active_searches > 0 and not expired():
                return
            if (self.transcript_stop is not stop or stop.is_set() or self.main.closing
                    or self.transcript_job.get('id') != ident
                    or not (self.transcript_job.get('online') or {}).get('searching')):
                return
            if expired():
                self.transcript_job = dict(self.transcript_job, online=dict(searching=False))
                return
            current = self.main.store.get(ident)
            if not current or stamp(current) != source or expired():
                found = None
            online = dict(searching=False, stamp=source[1:])
            if found:
                online['found'] = found
            self.transcript_job = dict(self.transcript_job, online=online)
            if found and self.transcript_job.get('action') in ('refusal', 'empty') and not saved:
                if self.lyrics and self.lyrics['id'] == ident:
                    self.use_online_lyrics(row)
            self.publish()

        def begin_online(phrase=''):
            nonlocal active_searches, by_words
            if search_stopped() or (phrase and by_words):
                return
            by_words = by_words or bool(phrase)
            active_searches += 1
            self.transcript_job = dict(self.transcript_job, online=dict(searching=True))
            QTimer.singleShot(max(1, int((deadline-time.monotonic()) * 1000)), lambda: online_done(None))
            self.main.run_async(lambda: online_work(phrase), online_done, lambda _: online_done(None))

        def show_progress(data):
            if self.transcript_stop is not stop or stop.is_set() or not self.transcript_job.get('busy'):
                return
            message, preview = data
            self.transcript_job = dict(self.transcript_job, message=message, preview=preview)
            if not by_words and not saved and not search_stopped():
                phrase = transcript_search_phrase(dict(parts=preview or []))
                if phrase:
                    begin_online(phrase)

        def progress(message, preview=None):
            self.main.incoming.emit('callback', (show_progress, (message, preview)))

        def work():
            try:
                self.codex.effort = effort
                result = transcribe(self.codex, source[0], progress, lambda: stop.is_set() or self.main.closing,
                                     mode, saved, selected)
                return dict(result=dict(result, effort=effort))
            except CodexError as exc:
                return dict(error=str(exc), action=exc.action, operation=operation, start=selected)
            except Exception:
                return dict(error='Не удалось запустить распознавание. Проверь Codex и аудиофайл.')

        def finish(outcome):
            if self.transcript_stop is not stop:
                return
            online = self.transcript_job.get('online') if self.transcript_job.get('id') == ident else None
            self.transcript_job = dict(id=ident)
            if stop.is_set() or self.main.closing:
                return
            if online:
                self.transcript_job['online'] = online
            current = self.main.store.get(ident)
            if not current or stamp(current) != source:
                self.transcript_job = dict(id=ident, error='Трек изменился. Запусти распознавание заново.')
            elif 'result' in outcome:
                state = self.main.store.read_lyrics_reader(ident)
                if (operation is None and state.get('transcript') and state.get('audioStamp') == source
                        and not empty_transcript(state['transcript'].get('parts', []))):
                    outcome['result']['previous'] = {k:v for k,v in state['transcript'].items() if k != 'previous'}
                state.update(transcript=outcome['result'], audioStamp=source)
                if self.lyrics and self.lyrics['id'] == ident:
                    self.lyrics = dict(self.lyrics, transcript=state['transcript'], audioStamp=source)
                try:
                    self.main.store.save_lyrics_reader(ident, state)
                except (OSError, sqlite3.Error):
                    self.transcript_job = dict(id=ident, error='Не удалось сохранить текст на диск.')
                if not by_words and not saved and not search_stopped():
                    phrase = transcript_search_phrase(outcome['result'])
                    if phrase:
                        begin_online(phrase)
            else:
                self.transcript_job.update(outcome)
                if (outcome.get('action') in ('refusal', 'empty') and not saved
                        and (online or {}).get('found') and not online.get('used')
                        and self.lyrics and self.lyrics['id'] == ident):
                    self.use_online_lyrics(row)
            self.publish()

        if operation == 'undo':
            if saved.get('previous'):
                finish(dict(result=saved['previous']))
            return
        self.transcript_job = dict(id=ident, busy=True, message='Подключаем Codex…')
        if not by_content and not saved:
            begin_online()
        self.main.run_async(work, finish, lambda _: finish(dict(error='Распознавание прервалось.')))

    def _apply_transcript_online(self, row, record):
        if not record or not record.get('plainLyrics'):
            return False
        if not self.lyrics or self.lyrics['id'] != row['id']:
            self.open_lyrics(row)
        records = merge_lyrics([record], self.lyrics.get('records', []))
        self.lyrics = dict(self.lyrics, records=records, preferred=record['key'], error='', verificationSites={})
        self.remember_lyrics()
        return True

    def use_online_lyrics(self, row):
        online = self.transcript_job.get('online') if self.transcript_job.get('id') == row['id'] else None
        record = online.get('found') if online else None
        if not record or not record.get('plainLyrics') or (stamp(row) or [])[1:] != online.get('stamp'):
            raise ValueError('Точный текст ещё не найден.')
        self._apply_transcript_online(row, record)
        self.transcript_job = dict(self.transcript_job, online={'searching': False, 'used': record['key']})
        self.notify('Найденный текст добавлен')
        self.publish()

    def open_lyrics(self, row):
        track_artist, track_title = song_query(row)
        saved = saved_reader(self.main.store, row)
        artist, title = track_artist, track_title
        saved_title = saved.get('title', '')
        if saved_title and not saved_title.startswith(('http://', 'https://')):
            artist, title = saved.get('artist', track_artist), saved_title
        local = [dict(artistName=track_artist, trackName=track_title, plainLyrics=row[field], source=source)
                 for field, source in (('manual_lyrics', 'Вручную'), ('submitted_lyrics', 'От зрителя'))
                 if row.get(field)]
        cached = [dict(record, cachedCopy=True) for record in saved.get('records', [])
                  if not record.get('needsVerification')]
        playing = []
        if row['id'] == self.main.playing_track_id():
            playing = [record for record in self.main.lyrics_candidates or []
                       if record.get('source') not in ('Вручную', 'От зрителя')]
        records = merge_lyrics(lyrics_view(row, local, artist, title), cached, lyrics_view(row, playing, artist, title))
        preferred = saved.get('preferred', '')
        generation = self.next_lyrics_revision()
        ai = saved.get('ai')
        if ai and not ai.get('verified'):
            used = {record['sourceUrl'] for record in cached if record.get('plainLyrics')}
            links = [choice for choice in ai.get('choices', []) if choice['url'] in used]
            ai = dict(ai, choices=links) if links else None
        self.lyrics = {'id': row['id'], 'artist': artist, 'title': title or row['title'],
                       'manual': row.get('manual_lyrics') or '',
                       'records': records, 'error': '', 'loading': False, 'generation': generation,
                       'ai': dict(ai, id=generation, loading=False, error='') if ai else None,
                       'preferred': preferred if any(record['key'] == preferred for record in records) else '',
                       'reading': saved.get('reading', {})}
        if (saved.get('transcript') and saved.get('audioStamp') == stamp(row)
                and not empty_transcript(saved['transcript'].get('parts', []))):
            self.lyrics.update(transcript=saved['transcript'], audioStamp=saved['audioStamp'])
        if saved.get('checkedCredits'):
            self.lyrics['checkedCredits'] = True
        if saved.get('autoAudio'):
            self.lyrics['autoAudio'] = saved['autoAudio']
        background = getattr(self, 'background', None)
        if background:
            failure = background.failures.get(row['id'], {})
            self.lyrics['verificationSites'] = failure.get('sites', {})

    def remember_lyrics(self):
        view = self.lyrics
        state = {field: view[field] for field in ('artist', 'title', 'preferred', 'reading', 'transcript', 'audioStamp', 'autoAudio', 'checkedCredits')
                 if field in view}
        state['records'] = [record for record in view['records'] if not record.get('needsVerification')
                            and record['source'] not in ('Вручную', 'От зрителя')]
        ai = view.get('ai')
        if ai and ai.get('choices') and not any(c.get('needsVerification') for c in ai['choices']):
            state['ai'] = {field: ai[field] for field in ('artist', 'title', 'choices', 'notice', 'verified') if field in ai}
        try:
            self.main.store.save_lyrics_reader(view['id'], state)
        except (OSError, sqlite3.Error):
            logging.warning('Не удалось сохранить окно текста песни', exc_info=True)

    def next_lyrics_revision(self):
        self.lyrics_revision += 1
        return self.lyrics_revision

    def search_lyrics(self, row, artist, title, force):
        if not title.strip():
            raise ValueError('Укажи название песни.')
        generation = self.next_lyrics_revision()
        same_query = (self.lyrics['artist'], self.lyrics['title']) == (artist, title)
        self.lyrics = dict(self.lyrics, artist=artist, title=title, loading=True, generation=generation, error='',
                           records=self.lyrics['records'] if same_query else [r for r in self.lyrics['records']
                               if r['source'] in ('Вручную', 'От зрителя')])
        blocked = {}
        performer = artist
        self.lyrics['verificationSites'] = {}

        def active():
            return self.lyrics and self.lyrics['id'] == row['id'] and self.lyrics['generation'] == generation and not self.main.closing

        def update(records=None, error='', complete=True):
            if active():
                current = self.lyrics['records']
                pinned = [record for record in current if record['source'] in ('Вручную', 'От зрителя')
                          or record['key'] == self.lyrics.get('preferred')]
                if records:
                    current = merge_lyrics(pinned, records, current if same_query else [])
                sites = {}
                if complete and not any(r.get('plainLyrics') and r.get('recommended') or r.get('instrumental')
                                        for r in current):
                    sites = dict(blocked)
                    for record in current:
                        if record.get('needsVerification'):
                            sites[record['source']] = record.get('sourceUrl', '')
                self.lyrics = dict(self.lyrics, loading=not complete, error='' if sites else error,
                                   records=current, verificationSites=sites)
                if records or complete:
                    self.remember_lyrics()
                self.publish()
                if (sites and not getattr(self, 'prompted_sites', set()) and not self.verification
                        and not self.lyrics.get('ai') and not self.lyrics.get('transcript')
                        and not self.lyrics.get('siteSearch') and not self.transcript_job.get('busy')):
                    site = 'Genius' if 'Genius' in sites else 'ReRuRa'
                    self.prompted_sites = set(sites)
                    self.verify_lyrics(row, dict(source=site, url=sites[site], artist=performer, title=title,
                                                 needsVerification=True, exact=True))

        def lookup():
            nonlocal performer
            cancelled = lambda: not active()
            soundcloud = row.get('source') == 'SoundCloud'
            performer = artist or (recover_soundcloud_artist(self.main.store, row, cancelled) if soundcloud else '')
            error = None
            try:
                def progress(records):
                    data = lyrics_view(row, records, performer, title)
                    self.main.incoming.emit('callback', (lambda results: update(results, complete=False), data))

                result = self.main.lyrics_resolver.search_sources(performer, title, row.get('duration', 0),
                    row=row, force=force, cancelled=cancelled, progress=progress,
                    on_blocked=blocked.setdefault)
            except LyricsError as exc:
                error, result = exc, []
            if soundcloud and not any(plain_text(record) or record.get('instrumental') for record in result):
                fallback = soundcloud_lyrics(self.main.store, row, cancelled, force=force)
                if fallback:
                    result = [fallback, *result]
            if not result and error:
                raise error
            return lyrics_view(row, result, performer, title)

        self.main.run_async(lookup, update, lambda error: update(error=error))

    def search_ai_lyrics(self, row, data):
        if not self.lyrics or self.lyrics['id'] != row['id']:
            self.open_lyrics(row)
        if (self.lyrics.get('ai') or {}).get('loading'):
            return
        deadline = time.monotonic() + 55
        prior_text = self.lyrics.get('transcript')
        phrase = transcript_search_phrase(prior_text)
        artist = str(data.get('artist', self.lyrics['artist']))[:300].strip()
        title = str(data.get('title', self.lyrics['title']))[:300].strip()
        generation = self.next_lyrics_revision()
        self.lyrics = dict(self.lyrics, verificationSites={}, ai={'id': generation, 'artist': artist, 'title': title, 'model': 'Codex',
                                           'choices': [], 'loading': True, 'error': ''})

        def active():
            return (self.lyrics and self.lyrics['id'] == row['id'] and not self.main.closing
                    and (self.lyrics.get('ai') or {}).get('id') == generation)

        def update_model(model):
            if active():
                self.lyrics = dict(self.lyrics, ai=dict(self.lyrics['ai'], model=model))
                self.publish()

        def using(model):
            self.main.incoming.emit('callback', (update_model, model))

        blocked = []

        def done(result=None, error=''):
            if not active():
                return
            if isinstance(result, dict) and result.get('plainLyrics'):
                self.lyrics = dict(self.lyrics, ai=None)
                self.use_lyrics(row, result, artist, title)
                self.notify('Текст найден · ' + result['source'])
                self.publish()
                return
            selected, notice = result or ([], '')
            manual = bool(blocked and not selected)
            if manual:
                url = next((link for link in blocked if link), '')
                selected = [{'source': 'Genius', 'url': url, 'needsVerification': True}]
            self.lyrics = dict(self.lyrics, ai=dict(self.lyrics['ai'], loading=False, choices=selected, verified=not manual,
                notice=notice, error='' if selected else error or 'Прямые ссылки на эту песню не найдены.'))
            self.remember_lyrics()
            if len(selected) == 1:
                self.load_ai_lyrics(row, selected[0])
            self.publish()

        def lookup():
            cancelled = lambda: not active() or time.monotonic() >= deadline
            candidates = []
            record = web_candidate(APP, self.main.lyrics_resolver, artist, title, cancelled,
                                   row=row, phrase=phrase, status=using, candidates=candidates)
            if record or cancelled():
                return record

            def source_links():
                if cancelled():
                    return []
                records = (self.lyrics or {}).get('records', [])
                return self.main.lyrics_resolver.search_page_links(artist, title, records, cancelled=cancelled,
                                                                  on_blocked=blocked.append)

            return search_lyrics_links('', artist, title, source_links, cancelled=cancelled, using=using,
                                       indexed=(lambda: (candidates, [])) if candidates else None,
                                       confirm=lambda choices: self.main.lyrics_resolver.confirm_page_links(
                                           choices, artist, title, cancelled=cancelled, on_blocked=blocked.append))

        self.main.run_async(lookup, done, lambda error: done(error=str(error)))

    def load_ai_lyrics(self, row, choice):
        ai = self.lyrics['ai']
        if ai.get('opening'):
            return
        if choice['source'] == 'Genius':
            self.verify_lyrics(row, dict(choice, artist=ai['artist'], title=ai['title'], exact=True))
            return
        self.lyrics = dict(self.lyrics, ai=dict(ai, opening=choice['url'], error=''))
        provider = self.main.lyrics_resolver.rerura

        def active():
            return self.lyrics and self.lyrics['id'] == row['id'] and (self.lyrics.get('ai') or {}).get('id') == ai['id']

        def done(record=None, verification=False, error=''):
            if active():
                self.lyrics = dict(self.lyrics, ai=dict(self.lyrics['ai'], opening='', error=error))
                if verification:
                    self.verify_lyrics(row, dict(choice, artist=ai['artist'], title=ai['title'], exact=True))
                elif record:
                    self.use_lyrics(row, record, ai['artist'], ai['title'])
                self.publish()

        def lookup():
            try:
                record = provider.page(choice['url'], ai['artist'], ai['title'], cancelled=lambda: not active())
                return record, False, '' if record else 'Страница не содержит текст выбранной версии песни.'
            except ReruraVerificationRequired:
                return None, True, ''
            except LyricsError as error:
                return None, False, str(error)

        self.main.run_async(lookup, lambda result: done(*result), lambda error: done(error=str(error)))

    def use_lyrics(self, row, record, artist, title):
        records = lyrics_view(row, [record], artist, title)
        if records:
            previous = [r for r in self.lyrics['records'] if not r.get('needsVerification')]
            self.lyrics = dict(self.lyrics, records=merge_lyrics(records, previous),
                               generation=self.next_lyrics_revision(), loading=False, siteSearch='', siteRequest=None,
                               preferred=records[0]['key'], artist=artist, title=title, error='', verificationSites={})
            self.remember_lyrics()

    def close_verification(self):
        if self.verification:
            self.verification.close()
            self.verification = None

    def open_lyrics_site(self, row, data):
        if not self.lyrics or self.lyrics['id'] != row['id']:
            self.open_lyrics(row)
        if data.get('needsVerification') or lyric_link(data.get('url')) or not any(self.index_configured.values()):
            self.verify_lyrics(row, data)
            return
        source = 'ReRuRa' if data.get('source') == 'ReRuRa' else 'Genius'
        if self.lyrics.get('siteSearch') == source:
            return
        artist, title = song_query(row)
        artist, title = str(data.get('artist') or artist)[:300], str(data.get('title') or title)[:300]
        request = self.next_lyrics_revision()
        self.lyrics = dict(self.lyrics, siteSearch=source, siteRequest=request)

        def active():
            return (self.lyrics and self.lyrics['id'] == row['id'] and self.lyrics.get('siteRequest') == request
                    and not self.main.closing)

        def done(result):
            if active():
                self.lyrics = dict(self.lyrics, siteSearch='')
                match = result or {'source': source, 'url': ''}
                self.verify_lyrics(row, {**data, **match, 'exact': bool(result)})
                self.publish()

        def lookup():
            cancelled = lambda: not active()
            links, _ = indexed_links(artist, title, source=source, cancelled=cancelled)
            if confirmed := next((choice for choice in links if choice.get('pageTitle')), None):
                return confirmed
            links = self.main.lyrics_resolver.confirm_page_links(links, artist, title, cancelled=cancelled)
            return links[0] if links else None

        self.main.run_async(lookup, done, lambda _: done(None))

    def verify_lyrics(self, row, data):
        from web_verification import GeniusVerification, ReruraVerification
        artist, title = song_query(row)
        artist, title = str(data.get('artist') or artist)[:300], str(data.get('title') or title)[:300]
        source = 'ReRuRa' if data.get('source') == 'ReRuRa' else 'Genius'
        choice = lyric_link(data.get('url'))
        url = choice['url'] if choice and choice['source'] == source else ''
        if not self.lyrics or self.lyrics['id'] != row['id']:
            self.open_lyrics(row)

        key = (row['id'], source, artist, title, url)
        if self.verification and self.verification.lookup_key == key and not self.verification.closed:
            self.verification.showNormal()
            self.verification.raise_()
            self.verification.activateWindow()
            return
        self.close_verification()
        self.prompted_sites.add(source)
        profile = self.lyrics_browser.profile(source)
        profile.opened = True
        generation = self.lyrics['generation']

        def active():
            return (not self.main.closing and self.lyrics and self.lyrics['id'] == row['id']
                    and self.lyrics['generation'] == generation)

        def receive(link, text):
            if active():
                loaded = lyric_link(link)
                if not loaded or loaded['source'] != source:
                    return
                record = dict(artistName=artist, trackName=title, plainLyrics=text, source=source,
                              sourceUrl=loaded['url'], recommended=True)
                if source == 'Genius' and self.lyrics.get('ai'):
                    self.lyrics = dict(self.lyrics, ai=dict(self.lyrics['ai'], error=''))
                    if data.get('needsVerification'):
                        self.lyrics['ai'].update(verified=True, choices=[loaded])
                self.use_lyrics(row, record, artist, title)
                self.notify('Текст загружен с ' + source)
                self.publish()

        if source == 'ReRuRa':
            window = ReruraVerification(url or RERURA_URL + '/', receive, profile, artist, title)
        else:
            primary, featured = lyric_search_title(artist, title)
            query = ' '.join(filter(None, (artist, primary, featured)))
            url = url or 'https://genius.com/search?' + urlencode({'q': query})
            page_title = str(data.get('pageTitle') or title)[:300]
            window = GeniusVerification(url, receive, profile,
                                       expected=(artist, page_title) if data.get('exact') is True else None)
            if data.get('needsVerification'):
                # An unconfirmed URL must also match the artist, even on a direct hit.
                window.target = None
        window.lookup_key = key
        self.verification = window

        def forget():
            if self.verification is window:
                self.verification = None
                self.main.lyrics_resolver.session_changed(source)
                # The operator may have solved a challenge on the search page only.
                if (active() and data.get('needsVerification') and not self.transcript_job.get('busy')
                        and not self.lyrics.get('preferred')):
                    self.lyrics['ai'] = None
                    self.search_lyrics(row, artist, title, force=True)
                    self.publish()

        window.destroyed.connect(forget)
        window.show()
        window.raise_()
        window.activateWindow()
