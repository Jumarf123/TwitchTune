import React, { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { CircleAlert, CircleCheck, Disc3, FileAudio, History, ListMusic, Radio, Settings, Terminal, Trophy, Users, X } from 'lucide-react';
import { Albums, HistoryPage, Profiles, Queue, Settings as SettingsPage } from './library';
import { Ranking } from './ranking.jsx';
import { ResultCard } from './result-card';
import { Lyrics, Player, Review } from './studio';
import { ArtworkPreview, ArtworkPreviewContext, Button, Controls, Empty, IconButton, Logo, Modal } from './ui';
import { PixelBackdrop } from './backdrop';
import { useLiveSpectrum } from './spectrum';
import { defaultTheme, themes, themeVariables } from './themes';
import './styles.css';
import './eclipse.css';

const pages = [
  { id: 'queue', label: 'Очередь', icon: ListMusic },
  { id: 'history', label: 'История', icon: History },
  { id: 'ranking', label: 'Рейтинг', icon: Trophy },
  { id: 'profiles', label: 'Зрители', icon: Users },
  { id: 'albums', label: 'Альбомы', icon: Disc3 },
  { id: 'settings', label: 'Настройки', icon: Settings },
];

const compactViewport = window.matchMedia('(max-width: 640px)');
function subscribeToViewport(callback) {
  compactViewport.addEventListener('change', callback);
  return () => compactViewport.removeEventListener('change', callback);
}
const isCompactViewport = () => compactViewport.matches;

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'BREDIKTUNE не ответил.');
  return data;
}

function json(body) {
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

function App() {
  const [state, setState] = useState(null);
  const [connectionError, setConnectionError] = useState('');
  const [localNotice, setLocalNotice] = useState(null);
  const [dismissed, setDismissed] = useState(null);
  const [page, setPage] = useState('queue');
  const [settingsService, setSettingsService] = useState('vk');
  const [settingsSection, setSettingsSection] = useState('');
  const [showReview, setShowReview] = useState(true);
  const [compactReview, setCompactReview] = useState(false);
  const compact = useSyncExternalStore(subscribeToViewport, isCompactViewport);
  const [lyricsRow, setLyricsRow] = useState(null);
  const [artwork, setArtwork] = useState(null);
  const [resultRow, setResultRow] = useState(null);
  const [logOpen, setLogOpen] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [viewer, setViewer] = useState('');
  const [fileHover, setFileHover] = useState(false);
  const pending = useRef(Promise.resolve());
  const selectionIntent = useRef(null);
  const theme = state?.preferences.theme || defaultTheme;
  const accent = themes[theme].accent;
  const spectrum = useLiveSpectrum(Boolean(state));

  useLayoutEffect(() => {
    const root = document.documentElement;
    for (const [name, value] of Object.entries(themeVariables(theme))) root.style.setProperty(name, value);
  }, [theme]);

  useEffect(() => {
    const controller = new AbortController();
    let timer;
    let alive = true;
    let tag = '';
    async function poll() {
      try {
        const response = await fetch('/api/state', {
          signal: controller.signal, cache: 'no-store', headers: tag ? { 'If-None-Match': tag } : {},
        });
        if (response.status === 304) {
          if (alive) setConnectionError('');
          return;
        }
        const model = await response.json();
        if (!response.ok) throw new Error(model.error || 'BREDIKTUNE не ответил.');
        tag = response.headers.get('etag') || '';
        if (alive) {
          const intent = selectionIntent.current;
          if (intent) {
            const selected = model.queue?.find((row) => row.id === intent.id) ||
              model.history?.find((row) => row.id === intent.id);
            if (!selected || model.selected?.id === intent.id || Date.now() > intent.until) selectionIntent.current = null;
            else model.selected = selected;
          }
          if (model.criteria) setState(model);
          setConnectionError('');
        }
      } catch (error) {
        if (alive) setConnectionError(error.message);
      } finally {
        if (alive) timer = window.setTimeout(poll, 420);
      }
    }
    async function connect() {
      const fragment = new URLSearchParams(location.hash.slice(1));
      const token = fragment.get('session');
      try {
        if (token) {
          await request('/api/session', { ...json({ token }), signal: controller.signal });
          history.replaceState(null, '', location.pathname + location.search);
        }
        if (alive) poll();
      } catch (error) {
        if (alive) setConnectionError(error.message);
      }
    }
    connect();
    return () => { alive = false; controller.abort(); clearTimeout(timer); };
  }, []);

  const showError = useCallback((text) => {
    setLocalNotice({ id: 'local-' + Date.now(), text, kind: 'error' });
  }, []);

  const action = useCallback((type, data = {}) => {
    if (type === 'prefs') {
      setState((previous) => ({ ...previous, preferences: { ...previous.preferences, ...data } }));
    }
    if (type === 'draft') {
      setState((previous) => ({ ...previous, drafts: { ...previous.drafts, [data.id]: data.draft } }));
    }
    const next = pending.current.then(async () => {
      try {
        await request('/api/action', { ...json({ action: type, ...data }), keepalive: type === 'draft' });
        return true;
      } catch (error) {
        showError(error.message);
        return false;
      }
    });
    pending.current = next;
    return next;
  }, [showError]);

  const control = useCallback((id, op, value) => action('control', { id, op, value }), [action]);

  useEffect(() => {
    function toggle(event) {
      if (event.code === 'Space' && !event.repeat && !state?.dialog && !lyricsRow && !logOpen && !resultRow && !artwork &&
          !event.target.closest?.('button, input, textarea, select, a, [contenteditable]')) {
        event.preventDefault();
        action('toggle');
      }
    }
    window.addEventListener('keydown', toggle);
    return () => window.removeEventListener('keydown', toggle);
  }, [action, Boolean(state?.dialog), lyricsRow, logOpen, resultRow, artwork]);

  const notice = localNotice || state?.feedback;
  useEffect(() => {
    // A batch summary supersedes the last individual MP3 confirmation.
    if (localNotice?.id.startsWith('import-') && state?.feedback?.text === 'MP3 добавлен в очередь') {
      setDismissed(state.feedback.id);
    }
  }, [localNotice, state?.feedback?.id]);
  useEffect(() => {
    if (!notice) return;
    const timeout = window.setTimeout(() => {
      if (localNotice) setLocalNotice(null);
      else setDismissed(notice.id);
    }, 3000);
    return () => clearTimeout(timeout);
  }, [notice?.id]);

  const toast = notice && notice.id !== dismissed && <div key={notice.id} className={'toast ' + notice.kind} role={notice.kind === 'error' ? 'alert' : 'status'}>
      {notice.kind === 'error' ? <CircleAlert size={18} /> : <CircleCheck size={18} />}
      <span>{notice.text}</span><IconButton icon={X} label="Закрыть уведомление"
        onClick={() => localNotice ? setLocalNotice(null) : setDismissed(notice.id)} />
    </div>;

  function openPage(id, section = '') {
    setSettingsSection(section);
    setPage(id);
    setCompactReview(false);
    action('page', { page: id });
  }

  function openAlbum(id) {
    openPage('albums');
    if (id) action('album-open', { id });
  }

  function showLyrics(row) {
    if (lyricsRow?.id === row.id) return;
    setLyricsRow({ ...row, previousLyricsGeneration: state?.lyrics?.generation ?? 0 });
    action('lyrics-open', { id: row.id });
  }
  function closeLyrics(reading) {
    action('lyrics-close', { id: lyricsRow.id, reading });
    setLyricsRow(null);
  }

  const upload = useCallback(async (files) => {
    if (uploading) return showError('Дождись завершения импорта MP3.');
    if (!files.length) return showError('Перетащи файлы MP3 из Проводника.');
    setUploading(true);
    const errors = [];
    let importedCount = 0;
    let importedId;
    await pending.current;
    for (const file of files) {
      if (!/\.mp3$/i.test(file.name)) {
        errors.push(file.name + ' — поддерживается только MP3.');
        continue;
      }
      try {
        const imported = await request('/api/import-mp3', {
          method: 'POST',
          headers: { 'Content-Type': 'application/octet-stream',
            'X-File-Name': encodeURIComponent(file.name), 'X-Viewer': encodeURIComponent(page === 'queue' ? viewer : '') },
          body: file,
        });
        importedId = imported.id;
        importedCount++;
      } catch (error) {
        errors.push(file.name + ' — ' + error.message);
      }
    }
    if (importedId) {
      selectionIntent.current = { id: importedId, until: Date.now() + 1800 };
      setShowReview(true);
      await action('select', { id: importedId });
    }
    setUploading(false);
    if (errors.length || files.length > 1) {
      const summary = 'Добавлено в очередь: ' + importedCount + ' из ' + files.length;
      setLocalNotice({ id: 'import-' + Date.now(), kind: errors.length ? 'error' : 'success',
        text: [summary, ...errors.slice(0, 3)].join('\n') });
    }
  }, [action, page, showError, uploading, viewer]);

  useEffect(() => {
    const reset = () => setFileHover(false);
    function over(event) {
      if (!event.dataTransfer.types.includes('Files')) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'copy';
      setFileHover(true);
    }
    function leave(event) {
      if (!event.relatedTarget) reset();
    }
    function drop(event) {
      reset();
      if (!event.dataTransfer.types.includes('Files')) return;
      event.preventDefault();
      upload([...event.dataTransfer.files]);
    }
    window.addEventListener('dragenter', over);
    window.addEventListener('dragover', over);
    window.addEventListener('dragleave', leave);
    window.addEventListener('drop', drop);
    window.addEventListener('dragend', reset);
    window.addEventListener('blur', reset);
    return () => {
      window.removeEventListener('dragenter', over);
      window.removeEventListener('dragover', over);
      window.removeEventListener('dragleave', leave);
      window.removeEventListener('drop', drop);
      window.removeEventListener('dragend', reset);
      window.removeEventListener('blur', reset);
    };
  }, [upload]);

  const twitchLabel = state?.twitch.connected ? 'Twitch подключён' : state?.twitch.connecting ? 'Вход…' : 'Подключить Twitch';
  const header = <header className="app-header"><div className="header-inner">
    <Logo />
    {state && <nav className="workspace-nav" aria-label="Разделы BREDIKTUNE">
      {pages.map(({ id, label, icon: Icon }) =>
        <button type="button" key={id} aria-label={label} title={label} aria-current={id === page ? 'page' : undefined}
          onClick={() => openPage(id)}><Icon size={17} aria-hidden="true" /><span>{label}</span>
          {id === 'settings' && state.desktop?.updateAvailable && <i className="signal" title="Доступно обновление" />}</button>)}
    </nav>}
    {state && <div className="header-actions">
      <IconButton icon={Terminal} label="Журнал событий" onClick={() => setLogOpen(true)} />
      <Button kind={state.twitch.connected ? 'connected' : 'secondary'} icon={Radio}
        disabled={state.twitch.connecting} onClick={() => state.twitch.hasId === false
          ? openPage('settings', 'twitch') : action('connect')}
        aria-label={twitchLabel} title={state.twitch.status}>
        <span>{twitchLabel}</span>
      </Button>
    </div>}
  </div></header>;

  if (!state) return <div className="app">{header}<main className="loading">
    <Empty icon={connectionError ? CircleAlert : Radio} title={connectionError ? 'BREDIKTUNE недоступен' : 'Подключаем BREDIKTUNE'}
      body={connectionError || 'Ожидаем загрузку локальной очереди и настроек.'} />
  </main></div>;

  function onSelect(row) {
    setShowReview(true);
    if (page !== 'queue') setCompactReview(true);
    const intent = { id: row.id, until: Date.now() + 1800 };
    selectionIntent.current = intent;
    setState((previous) => ({ ...previous, selected: row }));
    action('select', { id: row.id }).then((ok) => {
      if (!ok && selectionIntent.current === intent) selectionIntent.current = null;
    });
  }
  const goSettings = (service) => {
    setSettingsService(service === 'yandex' ? service : 'vk');
    openPage('settings', service === 'donations' ? service : 'music');
  };
  const shared = { state, action, onSelect, goSettings, goAlbums: openAlbum };
  const current = state.now?.album_position ? state.queue.find((row) => row.id === state.currentId) : state.now;
  const reviewRow = state.selected || current;
  const reviewVisible = (compact ? compactReview : showReview) && !!reviewRow &&
    ['queue', 'history', 'ranking'].includes(page);
  return <ArtworkPreviewContext.Provider value={setArtwork}><div className="app" data-theme={theme}>
    <PixelBackdrop scene={state.preferences.scene} motion={state.preferences.motion} accent={accent}
      playing={state.player.playing} spectrum={spectrum} />
    {header}
    {fileHover && <div className="mp3-drop" role="status">
      <FileAudio size={36} aria-hidden="true" />
      <strong>{uploading ? 'Идёт импорт MP3…' : 'Отпусти, чтобы добавить в очередь'}</strong>
      <span>{uploading ? 'Дождись завершения импорта' : 'Один или несколько файлов MP3'}</span>
    </div>}
    {connectionError && <div className="offline" role="status">Соединение с BREDIKTUNE прервано. {connectionError}</div>}
    <div className="app-workspace">
    <main className={'main-layout' + (reviewVisible ? ' has-review' : '') + (page === 'queue' ? ' queue-workspace' : '')}>
      <div className="main-column">
        {page === 'queue' && <Queue {...shared} upload={upload} busy={uploading} viewer={viewer} setViewer={setViewer}
          canReview={!!reviewRow} showReview={reviewVisible}
          toggleReview={() => (compact ? setCompactReview : setShowReview)(true)} />}
        {page === 'history' && <HistoryPage {...shared} />}
        {page === 'ranking' && <Ranking {...shared} />}
        {page === 'profiles' && <Profiles {...shared} />}
        {page === 'albums' && <Albums {...shared} />}
        {page === 'settings' && <SettingsPage {...shared} control={control} section={settingsSection} setSection={setSettingsSection}
          musicService={settingsService} setMusicService={setSettingsService} />}
      </div>
      {reviewVisible && <aside className="studio" aria-label="Оценка записи">
        <Review key={reviewRow.id} row={reviewRow} state={state} action={action} showLyrics={showLyrics}
          onShare={setResultRow} onClose={() => (compact ? setCompactReview : setShowReview)(false)} />
      </aside>}
    </main>
    </div>
    <footer className="player-dock"><Player state={state} action={action} showLyrics={showLyrics}
      spectrum={spectrum} accent={accent} /></footer>
    {logOpen && <Modal title="Журнал событий" onClose={() => setLogOpen(false)} wide>
      {state.log.length ? <pre className="event-log">{state.log.join('\n')}</pre> :
        <Empty icon={Terminal} title="Событий пока нет" />}
    </Modal>}
    {lyricsRow && <Lyrics toast={toast} key={lyricsRow.id} row={lyricsRow} data={state.lyrics} action={action}
      job={state.transcriptJob} position={state.now?.id === lyricsRow.id ? state.player.position / 1000 : null}
      gemini={state.gemini} lyricsIndex={state.lyricsIndex} onClose={closeLyrics}
      onConfigure={(reading) => { closeLyrics(reading); openPage('settings'); }} />}
    {resultRow && state.preferences.shareCards &&
      <ResultCard key={resultRow.id} row={resultRow} criteria={state.criteria} theme={themes[theme]}
        onClose={() => setResultRow(null)} />}
    {state.dialog && <Modal key={state.dialog.id} title={state.dialog.title || 'BREDIKTUNE'} wide
      onClose={() => control(state.dialog.id, 'reject')}>
      {state.dialog.body.map((node, index) => <Controls key={node?.id ?? index} node={node} control={control} />)}
    </Modal>}
    {artwork && <ArtworkPreview key={artwork.src} artwork={artwork} onClose={() => setArtwork(null)} />}

    {!lyricsRow && toast}
  </div></ArtworkPreviewContext.Provider>;
}

createRoot(document.getElementById('root')).render(<App />);
