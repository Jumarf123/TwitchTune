const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { mkdtemp, readFile, rm } = require('node:fs/promises');
const { tmpdir } = require('node:os');
const { dirname, join, resolve } = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { test } = require('node:test');
const { _electron } = require('../../web/node_modules/playwright');

test('Electron hosts the app, uses the Yandex choice and closes its owned engine', { timeout: 65000 }, async () => {
  const tempRoot = resolve(tmpdir());
  const profile = await mkdtemp(join(tempRoot, 'twitchtune-native-test-'));
  assert.equal(dirname(resolve(profile)), tempRoot);
  const executablePath = process.env.TWITCHTUNE_DESKTOP_EXE || require('electron');
  const desktopDirectory = resolve(__dirname, '..');
  let desktop;
  let desktopProcess;
  let endpoint;
  try {
    desktop = await _electron.launch({
      executablePath,
      args: [...(process.env.TWITCHTUNE_DESKTOP_EXE ? [] : [desktopDirectory]), '--user-data-dir=' + join(profile, 'chromium')],
      env: { ...process.env, TWITCHTUNE_PROFILE_DIR: join(profile, 'engine'),
        TWITCHTUNE_DESKTOP_SMOKE: '1', QT_QPA_PLATFORM: 'offscreen', PYTHONUTF8: '1' },
      timeout: 30000,
    });
    desktopProcess = desktop.process();
    const page = await desktop.firstWindow();
    page.setDefaultTimeout(12000);
    await page.getByRole('heading', { name: 'Очередь', exact: true }).waitFor();
    endpoint = new URL(page.url()).origin;
    assert.match(endpoint, /^http:\/\/127\.0\.0\.1:\d+$/);
    assert.equal(await page.evaluate(() => typeof window.require), 'undefined');
    const sandbox = await desktop.evaluate(({ BrowserWindow }) => {
      const preferences = BrowserWindow.getAllWindows()[0].webContents.getLastWebPreferences();
      return [preferences.contextIsolation, preferences.nodeIntegration, preferences.sandbox];
    });
    assert.deepEqual(sandbox, [true, false, true]);
    const clipboardPermission = async (name) => page.evaluate(async (name) =>
      (await navigator.permissions.query({ name, allowWithoutGesture: false })).state, name);
    assert.equal(await clipboardPermission('clipboard-write'), 'granted');
    assert.equal(await clipboardPermission('clipboard-read'), 'denied');

    const getState = () => page.evaluate(() => fetch('/api/state').then((response) => response.json()));
    assert.equal((await getState()).preferences.theme, 'eclipse');
    assert.equal((await getState()).network.ruRunning, true);
    assert.equal((await getState()).gemini.models.length, 3);
    const getZoom = () => desktop.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].webContents.getZoomFactor());
    const nativeZoom = (keyCode) => desktop.evaluate(({ BrowserWindow }, keyCode) => {
      const win = BrowserWindow.getAllWindows()[0];
      win.focus();
      win.webContents.focus();
      win.webContents.sendInputEvent({ type: 'keyDown', keyCode, modifiers: ['control'] });
      win.webContents.sendInputEvent({ type: 'keyUp', keyCode, modifiers: ['control'] });
    }, keyCode);
    const expectZoom = async (factor) => {
      for (let attempt = 0; attempt < 20; attempt++) {
        if (Math.abs((await getZoom()) - factor) < .001) return;
        await delay(50);
      }
      assert.fail('Expected zoom ' + factor + ', got ' + await getZoom());
    };
    await nativeZoom('=');
    await expectZoom(1.1);
    const physicalZoom = (code, key) => desktop.evaluate(({ BrowserWindow }, input) => {
      BrowserWindow.getAllWindows()[0].webContents.emit('before-input-event', { preventDefault() {} },
        { ...input, type: 'keyDown', control: true });
    }, { code, key });
    await physicalZoom('Equal', 'ю');
    await expectZoom(1.2);
    await physicalZoom('Minus', 'х');
    await expectZoom(1.1);
    const originalSize = await desktop.evaluate(({ BrowserWindow }) => {
      const win = BrowserWindow.getAllWindows()[0];
      const size = win.getSize();
      win.setSize(360, 440);
      return size;
    });
    await page.waitForFunction(() => innerWidth >= 320 && innerWidth < 400 &&
      document.documentElement.scrollWidth <= innerWidth &&
      document.querySelector('.player-dock').getBoundingClientRect().bottom <= innerHeight);
    await desktop.evaluate(({ BrowserWindow }, size) => BrowserWindow.getAllWindows()[0].setSize(...size), originalSize);
    await expectZoom(1.1);
    await nativeZoom('0');
    await expectZoom(1);

    const pageButton = (name) => page.getByRole('navigation').getByRole('button', { name, exact: true });
    await pageButton('Настройки').click();
    const vk = page.getByRole('heading', { name: /VK МУЗЫКА \/ СВОЙ АККАУНТ/i });
    await vk.waitFor();
    const settings = page.getByRole('main');
    await settings.getByRole('button', { name: 'Войти в DonationAlerts' }).waitFor();
    await settings.getByRole('button', { name: 'Подключить DonateX' }).waitFor();
    if (process.env.TWITCHTUNE_DESKTOP_EXE) {
      await settings.getByRole('button', { name: 'Проверить обновления' }).waitFor();
    }
    const yandexOption = page.locator('option').filter({ hasText: /^Яндекс Браузер$/ });
    const vkSelect = settings.locator('#settings-music select').filter({ has: yandexOption }).first();
    await vkSelect.selectOption({ label: 'Яндекс Браузер' });
    await settings.getByText('Источник входа сохранён. Нажми «Проверить вход».', { exact: true }).waitFor();
    await page.getByRole('button', { name: 'Яндекс Музыка', exact: true }).click();
    await page.getByRole('heading', { name: /ЯНДЕКС МУЗЫКА \/ ПРЯМАЯ ЗАГРУЗКА/ }).waitFor();
    const ytSelect = settings.locator('#settings-music select').filter({ has: yandexOption }).first();
    await ytSelect.selectOption({ label: 'Яндекс Браузер' });
    for (let attempt = 0; attempt < 30; attempt++) {
      if ((await getState()).yandex.mode === 'yandex') break;
      if (attempt === 29) throw new Error('Yandex Music did not persist the selected browser mode');
      await delay(100);
    }

    await pageButton('Очередь').click();
    const buffer = await readFile(resolve(desktopDirectory, '..', 'tests', 'fixtures', 'silence-6s.mp3'));
    await page.getByLabel('Файлы MP3').setInputFiles({ name: 'Проверка окна.mp3', mimeType: 'audio/mpeg', buffer });
    await page.getByRole('button', { name: 'Воспроизвести Проверка окна', exact: true }).click();
    const player = page.getByRole('region', { name: 'Плеер' });
    await player.locator('.waveform-seek').waitFor();
    assert.equal((await getState()).player.waveform.length, 144);
    const seek = player.getByRole('slider', { name: 'Позиция воспроизведения' });
    const first = Number(await seek.inputValue());
    await page.waitForFunction((first) => Number(document.querySelector('input[aria-label="Позиция воспроизведения"]').value) > first, first);
    await player.getByRole('button', { name: 'Пауза', exact: true }).click();
    await player.getByRole('button', { name: 'Воспроизвести', exact: true }).waitFor();

    const tone = join(profile, 'Спектр.mp3');
    const ffmpeg = process.env.TWITCHTUNE_DESKTOP_EXE
      ? join(dirname(executablePath), 'resources', 'TwitchTuneWeb', '_internal', 'ffmpeg', 'ffmpeg.exe')
      : 'ffmpeg';
    execFileSync(ffmpeg, ['-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'sine=frequency=62:duration=1.7',
      '-f', 'lavfi', '-i', 'sine=frequency=12000:duration=1.7', '-f', 'lavfi', '-i', 'anullsrc=d=1.7:r=44100:cl=mono',
      '-filter_complex', '[0:a][1:a][2:a]concat=n=3:v=0:a=1', tone], { windowsHide: true });
    await page.getByLabel('Файлы MP3').setInputFiles(tone);
    await page.getByRole('button', { name: 'Воспроизвести Спектр', exact: true }).click();
    const readBand = ({ minimum, maximum, quiet }) => {
      const canvas = document.querySelector('canvas.spectrum');
      if (!canvas?.width || !canvas?.height) return false;
      const { width, height } = canvas;
      const data = canvas.getContext('2d').getImageData(0, 0, width, height).data;
      let band = 0, strongest = 0;
      for (let index = 0; index < 28; index++) {
        const x = Math.floor(index * width / 28);
        let y = 0;
        while (y < height && data[(y * width + x) * 4 + 3] === 0) y++;
        if (height - y > strongest) { strongest = height - y; band = index; }
      }
      if (quiet) return strongest <= Math.max(2, height * .09);
      if (strongest <= height * .25 || band < minimum || band > maximum) return false;
      const backdrop = document.querySelector('.pixel-backdrop');
      const bounds = backdrop?.getBoundingClientRect();
      if (!bounds || bounds.left !== 0 || bounds.width < innerWidth - 1 || bounds.height < innerHeight - 1) return false;
      const backdropX = Math.floor((band + .5) / 28 * backdrop.width);
      const backdropY = Math.floor(backdrop.height * .54);
      const alpha = backdrop.getContext('2d').getImageData(backdropX, backdropY, 1, 1).data[3];
      return alpha >= 31;
    };
    await page.waitForFunction(readBand, { minimum: 0, maximum: 6 });
    await page.waitForFunction(readBand, { minimum: 24, maximum: 27 });
    await page.waitForFunction(readBand, { quiet: true });

    await pageButton('Рейтинг').click();
    await page.getByRole('heading', { name: 'Рейтинг', exact: true }).waitFor();
    const exited = desktop.waitForEvent('close');
    await desktop.evaluate(({ BrowserWindow }) => { BrowserWindow.getAllWindows()[0].close(); }).catch(() => {});
    await exited;
    await assert.rejects(fetch(endpoint + '/api/state', { signal: AbortSignal.timeout(2000) }));
    const config = JSON.parse(await readFile(join(profile, 'engine', 'settings.json'), 'utf8'));
    assert.equal(config.vk_auth, 'yandex');
    assert.equal(config.yandex_auth, 'yandex');
  } finally {
    if (desktopProcess?.exitCode === null && desktopProcess.signalCode === null) await desktop.close();
    await rm(profile, { recursive: true, force: true, maxRetries: 5 });
  }
});
