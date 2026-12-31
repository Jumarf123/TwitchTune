const { app, BrowserWindow, Menu, Tray, dialog, shell } = require('electron');
const { spawn } = require('node:child_process');
const { mkdtemp, readFile, writeFile, unlink, rmdir } = require('node:fs/promises');
const { tmpdir } = require('node:os');
const { basename, dirname, join, resolve } = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');

const root = resolve(__dirname, '..');
const icon = app.isPackaged ? join(process.resourcesPath, 'twitchtune.ico') : join(root, 'assets', 'twitchtune.ico');
const smokeTest = process.argv.includes('--smoke-test');
const startHidden = smokeTest || process.argv.includes('--start-in-tray');
let mainWindow, tray, child, connection, closing = false, closePending = false;

function launchAddress(raw) {
  const url = new URL(raw.trim());
  const match = /^#session=([A-Za-z0-9_-]{32,})$/.exec(url.hash);
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port ||
      url.pathname !== '/' || url.username || url.password || url.search || !match) {
    throw new Error('Движок вернул неверный адрес запуска.');
  }
  return { url, token: match[1] };
}

async function startEngine() {
  const bootFolder = await mkdtemp(join(tmpdir(), 'twitchtune-desktop-'));
  const ready = join(bootFolder, 'ready.url');
  const engine = app.isPackaged
    ? join(process.resourcesPath, 'TwitchTuneWeb', 'twitchtune_EU.exe')
    : process.env.TWITCHTUNE_DESKTOP_PYTHON || join(root, '.venv', 'Scripts', 'python.exe');
  const resources = app.isPackaged ? process.resourcesPath : join(root, 'web');
  const args = [
    ...(app.isPackaged ? [] : [join(root, 'web_app.py')]),
    '--desktop', '--no-browser', '--url-file', ready, '--static-dir', join(resources, 'dist'),
  ];
  if (smokeTest || process.env.TWITCHTUNE_DESKTOP_SMOKE === '1') args.push('--smoke-test');
  let failure;
  try {
    child = spawn(engine, args, {
      windowsHide: true,
      stdio: 'ignore',
      env: {
        ...process.env,
        ...(app.isPackaged ? { TWITCHTUNE_DESKTOP_EXECUTABLE: process.execPath } : {}),
      },
    });
    child.once('error', (error) => { failure = error; });
    const deadline = Date.now() + 22000;
    while (Date.now() < deadline) {
      if (failure || child.exitCode !== null || child.signalCode !== null || closing) break;
      let readyText;
      try {
        readyText = await readFile(ready, 'utf8');
      } catch (error) {
        if (error.code !== 'ENOENT') throw error;
      }
      if (readyText?.includes('#session=')) {
        const { url, token } = launchAddress(readyText);
        const login = await fetch(new URL('/api/session', url), {
          method: 'POST', headers: { Origin: url.origin, 'Content-Type': 'application/json' },
          body: JSON.stringify({ token }), signal: AbortSignal.timeout(2500),
        });
        const cookie = login.headers.get('set-cookie')?.split(';', 1)[0];
        if (!login.ok || !cookie) throw new Error('Локальный сеанс BREDIKTUNE не открылся.');
        return { url, cookie };
      }
      await delay(120);
    }
    if (failure) throw new Error('Не удалось запустить движок BREDIKTUNE.', { cause: failure });
    throw new Error('Движок BREDIKTUNE не запустился. Проверь, закрыта ли предыдущая версия с этим профилем.');
  } finally {
    await unlink(ready).catch(() => {});
    await rmdir(bootFolder).catch(() => {});
  }
}

function api(path, options = {}) {
  const { url, cookie } = connection;
  return fetch(new URL(path, url), {
    ...options,
    headers: { Origin: url.origin, Cookie: cookie, ...options.headers },
    signal: AbortSignal.timeout(2000),
  });
}

function isExternalHttps(raw) {
  try {
    const url = new URL(raw);
    return url.protocol === 'https:' && !!url.hostname && !url.username && !url.password;
  } catch {
    return false;
  }
}

function showWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

function connectWindow() {
  const origin = connection.url.origin;
  const win = new BrowserWindow({
    title: 'BREDIKTUNE', width: 1400, height: 900, minWidth: 360, minHeight: 440,
    icon, show: false, backgroundColor: '#09070c',
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  mainWindow = win;
  win.webContents.setZoomMode('isolated');
  let preferredZoom = 100;
  function fitZoom() {
    const [width, height] = win.getContentSize();
    const fit = Math.floor(Math.min(width / 320, height / 380) * 100);
    const percent = Math.max(70, Math.min(preferredZoom, fit));
    if (Math.round(win.webContents.getZoomFactor() * 100) !== percent) win.webContents.setZoomFactor(percent / 100);
  }
  win.on('resize', fitZoom);
  win.webContents.on('before-input-event', (event, input) => {
    if (!input.control || input.alt || input.meta || input.type !== 'keyDown') return;
    const code = input.code;
    const key = input.key;
    const current = Math.round(win.webContents.getZoomFactor() * 100);
    let percent;
    if (code === 'Digit0' || code === 'Numpad0' || key === '0') percent = 100;
    else if (code === 'Equal' || code === 'NumpadAdd' || key === '+' || key === '=') percent = current + 10;
    else if (code === 'Minus' || code === 'NumpadSubtract' || key === '-' || key === '_') percent = current - 10;
    else return;
    event.preventDefault();
    preferredZoom = Math.min(170, Math.max(70, percent));
    fitZoom();
  });
  const canWriteClipboard = (contents, permission, url, details) => {
    return contents === win.webContents && permission === 'clipboard-sanitized-write' &&
      details?.isMainFrame && URL.canParse(url) && new URL(url).origin === origin;
  };
  win.webContents.session.setPermissionRequestHandler((contents, permission, callback, details) =>
    callback(Boolean(canWriteClipboard(contents, permission, details.requestingUrl, details))));
  win.webContents.session.setPermissionCheckHandler((contents, permission, requestingOrigin, details) =>
    Boolean(canWriteClipboard(contents, permission, requestingOrigin, details)));
  win.webContents.on('will-navigate', (event, target) => {
    if (new URL(target).origin !== origin) event.preventDefault();
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (isExternalHttps(url)) shell.openExternal(url).catch(() => {});
    return { action: 'deny' };
  });
  win.once('ready-to-show', () => { if (!startHidden) showWindow(); });
  win.on('close', (event) => {
    if (closing) return;
    event.preventDefault();
    if (closePending) return;
    closePending = true;
    api('/api/state').then((response) => response.json()).then((state) => {
      if (state.desktop?.keepRunning && tray && !tray.isDestroyed() && !win.isDestroyed()) win.hide();
      else app.quit();
    }).catch(() => app.quit()).finally(() => { closePending = false; });
  });
  return win.loadURL(connection.url.href);
}

async function stopEngine() {
  if (!child || child.exitCode !== null || child.signalCode !== null || !child.pid) return;
  const processExited = new Promise((done) => child.once('exit', done));
  try {
    if (connection) {
      await api('/api/action', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'quit' }),
      });
      await Promise.race([processExited, delay(5000)]);
    }
  } catch {
    // Kill only the engine owned by this desktop session below.
  }
  if (child.exitCode === null && child.signalCode === null) {
    child.kill();
    await Promise.race([processExited, delay(1000)]);
  }
}

// A test upgrade uses a disposable profile and must never activate the live desktop.
if (smokeTest && process.env.TWITCHTUNE_PROFILE_DIR) {
  app.setPath('userData', resolve(process.env.TWITCHTUNE_PROFILE_DIR, 'smoke-chromium'));
}
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => showWindow());
  app.on('activate', () => showWindow());
  app.on('before-quit', (event) => {
    if (closing) return;
    event.preventDefault();
    closing = true;
    stopEngine().finally(() => app.exit(0));
  });
  app.whenReady().then(async () => {
    Menu.setApplicationMenu(null);
    connection = await startEngine();
    child.on('exit', (code) => {
      if (!closing && code !== 0) dialog.showErrorBox('BREDIKTUNE', 'Движок BREDIKTUNE завершился. Запусти приложение заново.');
      if (!closing) app.quit();
    });
    tray = new Tray(icon);
    tray.setToolTip('BREDIKTUNE');
    tray.setContextMenu(Menu.buildFromTemplate([
      { label: 'Открыть BREDIKTUNE', click: showWindow },
      { label: 'Выход', click: () => app.quit() },
    ]));
    tray.on('double-click', showWindow);
    await connectWindow();
    const markerIndex = process.argv.indexOf('--update-health-file');
    if (markerIndex !== -1 && process.env.TWITCHTUNE_PROFILE_DIR) {
      const marker = resolve(process.argv[markerIndex + 1] || '');
      const updates = resolve(process.env.TWITCHTUNE_PROFILE_DIR, 'updates');
      if (dirname(marker) !== updates || !/^[a-f0-9]{32}\.ready$/i.test(basename(marker))) {
        throw new Error('Неверный путь проверки обновления.');
      }
      // Confirm the renderer and engine have both started before committing the swap.
      for (let attempt = 0; attempt < 100; attempt++) {
        if (await mainWindow.webContents.executeJavaScript("!!document.querySelector('.app-workspace')")) break;
        if (attempt === 99) throw new Error('Интерфейс BREDIKTUNE не запустился.');
        await delay(120);
      }
      const state = await (await api('/api/state')).json();
      if (state.desktop.version !== app.getVersion()) throw new Error('Версии движка и окна не совпали.');
      await writeFile(marker, state.desktop.version, { flag: 'wx' });
    }
    if (smokeTest) app.quit();
  }).catch(async (error) => {
    if (closing) return;
    if (smokeTest) {
      console.error(error.message);
      closing = true;
      await stopEngine();
      app.exit(1);
      return;
    }
    dialog.showErrorBox('BREDIKTUNE', error.message);
    app.quit();
  });
}
