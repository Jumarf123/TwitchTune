import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { chromium } from 'playwright';

const root = fileURLToPath(new URL('../', import.meta.url));
const fixture = await readFile(join(root, 'tests', 'fixtures', 'silence-6s.mp3'));

function withCover(mp3) {
  const image = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAABgAAAAQCAIAAACDRijCAAAACXBIWXMAAA9hAAAPYQGoP6dpAAAAHElEQVQ4jWMsvrmUgRqAiSqmjBo0atCoQSPYIAAlkwIRLxLMvQAAAABJRU5ErkJggg==', 'base64');
  const picture = Buffer.concat([Buffer.from([0]), Buffer.from('image/png'), Buffer.from([0, 3, 0]), image]);
  const frame = Buffer.alloc(10);
  frame.write('APIC');
  frame.writeUInt32BE(picture.length, 4);
  const size = frame.length + picture.length;
  const tag = Buffer.from([0x49, 0x44, 0x33, 3, 0, 0, 0, 0, size >> 7, size & 0x7f]);
  return Buffer.concat([tag, frame, picture, mp3]);
}

function engine(profile) {
  const python = process.env.TWITCHTUNE_TEST_PYTHON ||
    join(root, '.venv', ...(process.platform === 'win32' ? ['Scripts', 'python.exe'] : ['bin', 'python']));
  const executable = process.env.TWITCHTUNE_TEST_EXE;
  const staticDir = process.env.TWITCHTUNE_TEST_STATIC;
  const linkFile = join(profile, 'test-url-' + randomUUID() + '.txt');
  const child = spawn(executable || python, executable
    ? ['--no-browser', '--smoke-test', '--url-file', linkFile, ...(staticDir ? ['--static-dir', staticDir] : [])]
    : ['web_app.py', '--no-browser', '--smoke-test'], {
    cwd: root,
    env: { ...process.env, TWITCHTUNE_PROFILE_DIR: profile, QT_QPA_PLATFORM: 'offscreen', PYTHONUTF8: '1' },
  });
  let output = '';
  child.stderr.on('data', (part) => { output += part; });
  let url;
  const ready = new Promise((resolve, reject) => {
    let probe;
    const stop = () => { clearTimeout(timer); clearInterval(probe); };
    const timer = setTimeout(() => { stop(); reject(new Error('BREDIKTUNE startup timed out\n' + output)); }, 25000);
    if (executable) probe = setInterval(async () => {
      try {
        const candidate = (await readFile(linkFile, 'utf8')).trim();
        if (!candidate.includes('#session=')) return;
        url = candidate;
        stop(); resolve(url);
      } catch (error) {
        if (error.code !== 'ENOENT') { stop(); reject(error); }
      }
    }, 120);
    child.once('error', (error) => { stop(); reject(error); });
    child.once('exit', () => { stop(); if (!url) reject(new Error('BREDIKTUNE exited\n' + output)); });
    let stdout = '';
    child.stdout.on('data', (part) => {
      stdout += part;
      url = /^http:\/\/127\.0\.0\.1:\d+\/#session=[A-Za-z0-9_-]+/m.exec(stdout)?.[0];
      if (url) { clearTimeout(timer); resolve(url); }
    });
  });
  return { child, ready, diagnostics: () => output };
}

test('production browser: import, playback, original review, beat, lyrics, history and dialogs', { timeout: 85000 }, async () => {
  const profile = await mkdtemp(join(tmpdir(), 'twitchtune-web-test-'));
  const { child, ready, diagnostics } = engine(profile);
  let browser;
  try {
    const url = await ready;
    const origin = new URL(url).origin;
    assert.equal((await fetch(origin + '/api/state')).status, 401);
    assert.equal((await fetch(origin + '/api/session', { method: 'POST', headers: { Origin: 'https://example.com' } })).status, 403);
    assert.equal((await fetch(origin + '/api/session', {
      method: 'POST', headers: { Origin: origin, 'Content-Type': 'application/json' }, body: JSON.stringify({ token: 'неверный' }),
    })).status, 401);
    browser = await chromium.launch({ headless: true, ...(process.platform === 'win32' ? { channel: 'chrome' } : {}) });
    const page = await browser.newPage({ viewport: { width: 1365, height: 653 } });
    page.setDefaultTimeout(9000);
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(url);
    await page.getByRole('heading', { name: 'Очередь', exact: true }).waitFor();
    assert.equal(new URL(page.url()).hash, '');

    const getState = () => page.evaluate(() => fetch('/api/state').then((response) => response.json()));
    assert.equal((await getState()).preferences.theme, 'eclipse');
    assert.equal((await getState()).preferences.scene, 'meter');
    const openPage = (name) => page.getByRole('navigation').getByRole('button', { name, exact: true }).click();
    const queue = () => page.getByRole('region', { name: 'Очередь', exact: true });
    const review = () => page.getByRole('region', { name: 'Оценка', exact: true });
    const player = () => page.getByRole('region', { name: 'Плеер', exact: true });
    const waitState = async (condition) => {
      const deadline = Date.now() + 8000;
      do {
        if (await page.evaluate(condition)) return;
        await new Promise((resolve) => setTimeout(resolve, 90));
      } while (Date.now() < deadline);
      assert.fail('Состояние движка не обновилось: ' + condition);
    };

    await page.getByRole('button', { name: 'Подключить Twitch', exact: true }).click();
    const setupButton = name => page.getByRole('button', { name, exact: true });
    await setupButton('Получить Client ID').waitFor();
    await page.getByLabel('Браузер для входа и ссылок').selectOption('opera');
    await setupButton('Пропустить шаг').click();
    await setupButton('Войти в DonationAlerts').waitFor();
    await setupButton('Подключить DonateX').waitFor();
    await setupButton('Закрыть и продолжить позже').click();
    await waitState(async () => {
      const prefs = (await (await fetch('/api/state')).json()).preferences;
      return prefs.browser === 'opera' && prefs.setupStep === 1;
    });
    await setupButton('Настроить приложение').click();
    await setupButton('Кабинет DonateX').waitFor();
    await setupButton('Оценка и звук').click();
    await page.getByLabel('Максимум баллов').fill('87');
    await setupButton('Применить').click();
    await waitState(async () => (await (await fetch('/api/state')).json()).preferences.maximum === 87);
    await setupButton('69').click();
    await setupButton('Готово').click();
    await openPage('Очередь');
    await page.getByRole('textbox', { name: 'Ник зрителя', exact: true }).fill('web_tester');
    await page.getByLabel('Файлы MP3').setInputFiles([
      { name: 'Сигнал.mp3', mimeType: 'audio/mpeg', buffer: withCover(fixture) },
      { name: 'Грув.mp3', mimeType: 'audio/mpeg', buffer: fixture },
      { name: 'Ритм.mp3', mimeType: 'audio/mpeg', buffer: fixture },
    ]);
    const track = queue().getByRole('button', { name: /Сигнал.*web_tester/ });
    const beat = queue().getByRole('button', { name: /Грув.*web_tester/ });
    await queue().getByRole('button', { name: /Ритм.*web_tester/ }).waitFor();
    const coverButton = queue().getByRole('button', { name: 'Открыть обложку «Сигнал»', exact: true });
    const coverDialog = page.getByRole('dialog', { name: 'Обложка · Сигнал', exact: true });
    const selectionBeforeCover = (await getState()).selected?.id;
    await coverButton.click();
    const fullCover = coverDialog.getByRole('img', { name: 'Обложка «Сигнал»', exact: true });
    await fullCover.waitFor();
    await fullCover.evaluate((image) => image.decode());
    assert(await fullCover.evaluate((image) => image.naturalWidth > 0 && image.clientWidth > 42));
    assert.equal((await getState()).selected?.id, selectionBeforeCover);
    assert.equal((await getState()).player.playing, false);
    await page.keyboard.press('Escape');
    await coverDialog.waitFor({ state: 'hidden' });
    await coverButton.press('Enter');
    await coverDialog.getByRole('button', { name: 'Закрыть', exact: true }).click();
    await track.click();
    await review().getByText('Сигнал', { exact: true }).waitFor();

    await review().getByRole('button', { name: 'Текст песни' }).click();
    const lyrics = page.getByRole('dialog', { name: 'Текст песни' });
    await lyrics.getByRole('button', { name: 'Вставить свой текст' }).click();
    await lyrics.getByRole('textbox', { name: 'Свой текст' }).fill('Мой текст\n' + 'Вторая строка\n'.repeat(75));
    await lyrics.getByRole('button', { name: 'Сохранить текст' }).click();
    await lyrics.getByText('Мой текст', { exact: false }).waitFor();
    const lyricsText = lyrics.getByLabel('Прокручиваемый текст песни');
    const moreLyrics = lyrics.getByRole('button', { name: 'Другие действия' });
    await moreLyrics.click();
    await lyrics.getByRole('button', { name: 'Открыть в Genius' }).waitFor();
    await moreLyrics.click();
    await lyrics.getByRole('button', { name: 'Открыть в Genius' }).waitFor({ state: 'hidden' });
    const lyricsSpace = () => lyricsText.evaluate((text) => {
      const dialog = text.closest('dialog');
      const tools = dialog.querySelector('.lyrics-actions');
      return {
        proportion: text.getBoundingClientRect().height / dialog.getBoundingClientRect().height,
        toolbarHeight: tools.getBoundingClientRect().height,
      };
    });
    assert((await lyricsSpace()).proportion >= 0.68);
    assert(await lyricsText.evaluate((node) => {
      if (node.scrollHeight <= node.clientHeight) return false;
      node.scrollTop = node.scrollHeight;
      const panel = node.closest('dialog').getBoundingClientRect();
      return node.scrollTop > 0 && node.getBoundingClientRect().bottom <= panel.bottom &&
        panel.top >= 0 && panel.bottom <= innerHeight;
    }));
    const handle = lyrics.locator('.drag-handle');
    const beforeDrag = await handle.boundingBox();
    await page.mouse.move(beforeDrag.x + 180, beforeDrag.y + 15);
    await page.mouse.down();
    await page.mouse.move(beforeDrag.x + 320, beforeDrag.y + 30, { steps: 7 });
    await page.mouse.up();
    assert((await handle.boundingBox()).x > beforeDrag.x + 100);
    await page.setViewportSize({ width: 390, height: 653 });
    await page.waitForFunction(() => {
      const rect = document.querySelector('.modal.modeless').getBoundingClientRect();
      return rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 && rect.bottom <= innerHeight;
    });
    const compact = await lyricsSpace();
    assert(compact.proportion >= 0.68 && compact.toolbarHeight <= 34, JSON.stringify(compact));
    await page.setViewportSize({ width: 1365, height: 653 });
    await lyrics.getByRole('button', { name: 'Увеличить текст' }).click();
    await lyricsText.evaluate((node) => { node.scrollTop = 100; });
    await lyrics.getByRole('button', { name: 'Закрыть', exact: true }).click();
    await lyrics.waitFor({ state: 'hidden' });
    await waitState(async () => (await (await fetch('/api/state')).json()).lyrics === null);
    await review().getByRole('button', { name: 'Текст песни' }).click();
    await lyricsText.waitFor();
    assert.deepEqual(await lyricsText.evaluate((node) => ({
      manual: node.textContent.includes('Мой текст'), fontSize: getComputedStyle(node).fontSize, scrollTop: node.scrollTop,
    })), { manual: true, fontSize: '17px', scrollTop: 100 });
    const auto = lyrics.getByRole('button', {name:'Auto', exact:true});
    await auto.click();
    await waitState(async () => (await (await fetch('/api/state')).json()).transcriptJob?.online?.used);
    await lyricsText.waitFor();
    assert((await lyricsText.innerText()).includes('Мой текст'));
    const toast = lyrics.locator('.toast');
    await toast.waitFor();
    assert.ok(await toast.evaluate(node => {
      const area = node.getBoundingClientRect();
      const bounds = node.closest('dialog').getBoundingClientRect();
      return area.left > bounds.left && area.right < bounds.right && area.bottom < bounds.bottom;
    }));
    if (process.env.LIRIK_PREVIEW) await lyrics.screenshot({path: process.env.LIRIK_PREVIEW + '-toast.png'});
    await toast.waitFor({state: 'detached', timeout: 3900});
    const switchText = lyrics.getByRole('button', {name:'ИИ-текст', exact:true});
    await switchText.click();
    await lyrics.getByRole('button', {name:'Распознать трек'}).waitFor();
    // Exercise the real reader without sending any audio or spending Codex quota.
    const demo = await getState();
    assert(demo.lyrics?.id);
    demo.lyrics.transcript = { duration: 6, passes: 1, elapsed: 3, parts: [
      { start: 0, end: 1, section: 'Вступление', voice: '0', text: '' },
      { start: 1, end: 3, section: 'Куплет 1', voice: '1', text: 'Пример[[вариант]] (пометка)' },
      { start: 3, end: 4, section: 'Куплет 1', voice: '2', text: 'Example' },
      { start: 4, end: 6, section: 'Припев', voice: '1', text: 'Пример' },
    ] };
    const transcriptState = route => route.fulfill({ json: demo });
    await page.route('**/api/state', transcriptState);
    const sheet = lyrics.getByRole('region', {name:'Расшифровка трека'});
    await sheet.getByText('Вступает голос 2').waitFor();
    await sheet.getByText('Возвращается голос 1').waitFor();
    await sheet.getByText('По голосам').waitFor();
    await sheet.getByText('00:00-00:01').waitFor();
    assert.equal(await sheet.locator('.transcript-alt').innerText(), '(вариант)');
    assert.equal(await sheet.locator('.transcript-alt').evaluate(node => getComputedStyle(node).color), 'rgb(112, 186, 255)');
    await lyrics.getByRole('button', {name:'Улучшить результат'}).waitFor();
    await page.setViewportSize({ width: 390, height: 653 });
    assert((await lyrics.locator('.lyrics-actions').boundingBox()).height <= 34);
    assert(await lyrics.locator('.lyrics-heading').evaluate(node => node.scrollWidth <= node.clientWidth));
    await lyrics.getByText('Codex · Medium', {exact:true}).waitFor();
    assert.equal(await lyrics.getByText(/Моя песня, права на текст/).count(), 0);
    assert(await sheet.evaluate(node => node.scrollWidth <= node.clientWidth));
    await page.setViewportSize({ width: 1365, height: 653 });
    await lyrics.getByRole('button', {name:'К источникам'}).click();
    const readyRecords = demo.lyrics.records;
    demo.lyrics.records = [];
    demo.lyrics.verificationSites = { Genius: '', ReRuRa: '' };
    await lyrics.getByRole('button', { name: 'Пройти проверку в Genius' }).waitFor();
    await lyrics.getByRole('button', { name: 'Пройти проверку в ReRuRa' }).waitFor();
    demo.transcriptJob = { id: demo.lyrics.id, busy: true, auto:true, background:true, message:'Auto · Слушаем запись…', preview: [
      { start: 0, draft: true, text: 'Строка ещё до конца ответа' },
    ] };
    await lyrics.getByText(/Можно закрыть окно. Auto продолжит поиск/).waitFor();
    await sheet.getByText('Строка ещё до конца ответа').waitFor();
    assert.equal(await lyrics.locator('.lyrics-verification').count(), 0);
    await lyrics.getByRole('button', {name:'Стоп', exact:true}).waitFor();
    assert.equal(await sheet.getByText('По голосам').count(), 0);
    demo.transcriptJob = {};
    demo.lyrics.records = readyRecords;
    demo.lyrics.generation++;
    await lyricsText.waitFor();
    assert((await lyricsText.innerText()).includes('Мой текст'));
    demo.feedback = null;
    const sample = ['На стекле дрожат огни', 'Город снова на повторе', 'Подожди, не уходи', 'Слышишь, как шумит здесь море?'];
    demo.lyrics.records = [{ ...readyRecords[0], source: 'lirik.web.id', sourceUrl: 'https://lirik.web.id/',
      cachedCopy: true, plainLyrics: ['[припев]', ...sample, ...sample, '[куплет 1: Исполнитель]',
        'Я рисую пальцем на окне дорогу через спящие дворы',
        'До рассвета три остановки'].join('\n\n') }];
    await lyricsText.getByRole('heading', { name: 'Припев' }).waitFor();
    await lyricsText.evaluate(node => { node.scrollTop = 0; });
    assert.equal(await lyricsText.locator('.lirik-stanza').count(), 3);
    const lineHeight = await lyricsText.locator('.lirik-line').evaluateAll(nodes =>
      nodes[1].getBoundingClientRect().top - nodes[0].getBoundingClientRect().top);
    assert.ok(lineHeight > 18 && lineHeight < 31);
    if (process.env.LIRIK_PREVIEW) await lyrics.screenshot({path: process.env.LIRIK_PREVIEW + '.png'});
    await page.setViewportSize({ width: 390, height: 653 });
    assert.ok(await lyricsText.evaluate(node => node.scrollWidth <= node.clientWidth));
    if (process.env.LIRIK_PREVIEW) await lyrics.screenshot({path: process.env.LIRIK_PREVIEW + '-mobile.png'});
    await page.setViewportSize({ width: 1365, height: 653 });
    await page.unroute('**/api/state', transcriptState);
    await lyrics.getByRole('button', { name: 'Закрыть', exact: true }).click();

    let releaseVolume, volumeReceived;
    const hold = new Promise((resolve) => { releaseVolume = resolve; });
    const requested = new Promise((resolve) => { volumeReceived = resolve; });
    const slowVolume = async (route) => {
      if (route.request().postDataJSON().action === 'volume') {
        volumeReceived();
        await hold;
      }
      await route.continue();
    };
    await page.route('**/api/action', slowVolume);
    const volume = player().getByRole('slider', { name: 'Громкость' });
    try {
      await volume.press('End');
      await Promise.race([requested, new Promise((_, reject) => {
        const timer = setTimeout(() => reject(new Error('Volume change was not sent')), 4000);
        timer.unref();
        requested.then(() => clearTimeout(timer));
      })]);
      assert.equal(await volume.inputValue(), '100');
      await page.waitForResponse('**/api/state');
      assert.equal(await volume.inputValue(), '100');
    } finally {
      releaseVolume();
    }
    await waitState(async () => (await (await fetch('/api/state')).json()).player.volume === 100);
    await page.unroute('**/api/action', slowVolume);

    const slider = await volume.boundingBox();
    await page.mouse.move(slider.x + slider.width - 4, slider.y + slider.height / 2);
    await page.mouse.down();
    try {
      await page.mouse.move(slider.x + slider.width * 0.38, slider.y + slider.height / 2, { steps: 8 });
      await waitState(async () => {
        const value = (await (await fetch('/api/state')).json()).player.volume;
        return value > 20 && value < 50;
      });
    } finally {
      await page.mouse.up();
    }
    const draggedVolume = Number(await volume.inputValue());
    await volume.hover();
    await page.mouse.wheel(0, -80);
    await page.waitForFunction(async (expected) => (await (await fetch('/api/state')).json()).player.volume === expected,
      draggedVolume + 2);

    await queue().getByRole('button', { name: 'Воспроизвести Сигнал', exact: true }).click();
    await player().getByRole('button', { name: 'Пауза', exact: true }).waitFor();
    assert.equal(await page.locator('.pixel-backdrop').getAttribute('data-playback'), 'playing');
    await player().locator('.waveform-seek').waitFor();
    assert.equal((await getState()).player.waveform.length, 144);
    await player().getByRole('button', { name: 'Пауза', exact: true }).click();
    await player().getByRole('button', { name: 'Воспроизвести', exact: true }).waitFor();
    assert.equal(await page.locator('.pixel-backdrop').getAttribute('data-playback'), 'idle');
    await page.setViewportSize({ width: 390, height: 480 });
    await player().getByRole('button', { name: 'Открыть обложку «Сигнал»', exact: true }).click();
    await fullCover.waitFor();
    assert(await coverDialog.evaluate((dialog) => {
      const bounds = dialog.getBoundingClientRect();
      return bounds.top >= 0 && bounds.right <= innerWidth && bounds.bottom <= innerHeight;
    }));
    assert.equal((await getState()).player.playing, false);
    await coverDialog.getByRole('button', { name: 'Закрыть', exact: true }).click();
    await page.setViewportSize({ width: 1365, height: 653 });

    await review().getByRole('checkbox', { name: 'Оценивать текст' }).uncheck();
    assert.equal(await review().getByRole('slider', { name: 'Текст', exact: true }).isDisabled(), true);
    for (const label of ['Бит', 'Флоу', 'Вайб', 'Сведение / мастеринг']) {
      await review().getByRole('slider', { name: label, exact: true }).press('End');
    }
    await review().getByRole('button', { name: 'Сохранить оценку' }).click();
    await waitState(async () => {
      const state = await (await fetch('/api/state')).json();
      return [...state.queue, ...state.history].some((row) => row.title === 'Сигнал' && row.rating === 69);
    });
    const scoredState = await getState();
    const original = [...scoredState.queue, ...scoredState.history].find((row) => row.title === 'Сигнал');
    assert.equal(original.review.version, 1);
    assert.equal(original.review.text_enabled, false);
    await page.setViewportSize({ width: 760, height: 465 });
    const inspectStudio = () => page.evaluate(() => {
      const queue = document.querySelector('.queue-panel').getBoundingClientRect();
      const review = document.querySelector('.review').getBoundingClientRect();
      const player = document.querySelector('.player-dock').getBoundingClientRect();
      const save = document.querySelector('.save-score').getBoundingClientRect();
      const inputs = document.querySelector('.review-inputs').getBoundingClientRect();
      const criteria = document.querySelector('.criteria').getBoundingClientRect();
      return {
        alignment: Math.abs(queue.top - review.top) < 2 && queue.right < review.left,
        dock: save.bottom <= review.bottom && review.bottom <= player.top && player.bottom <= innerHeight,
        criteriaFit: criteria.bottom <= inputs.bottom,
        noHorizontalOverflow: document.documentElement.scrollWidth <= innerWidth,
      };
    });
    assert.deepEqual(await inspectStudio(), { alignment: true, dock: true, criteriaFit: true, noHorizontalOverflow: true });
    assert.equal(await page.getByRole('button', { name: 'Вид для эфира', exact: true }).count(), 0);
    assert.equal(await page.getByText('Guilty Knight', { exact: true }).count(), 0);
    await player().getByRole('img', { name: 'Спектр звука' }).waitFor();
    await page.getByRole('navigation', { name: 'Разделы BREDIKTUNE' }).waitFor();
    await queue().getByRole('textbox', { name: 'Ссылка на трек' }).waitFor();
    await queue().getByRole('button', { name: 'Удалить Ритм', exact: true }).waitFor();
    assert.equal(await review().getByRole('textbox', { name: 'Комментарий' }).count(), 1);
    for (const viewport of [{ width: 390, height: 844 }, { width: 345, height: 410 }]) {
      await page.setViewportSize(viewport);
      await queue().getByRole('heading', { name: 'Очередь' }).waitFor();
      assert.equal(await review().isVisible(), false);
      assert(await queue().getByRole('button', { name: /Воспроизвести/ }).first().isVisible());
      assert(await player().getByRole('slider', { name: 'Громкость' }).isVisible());
      const requestForm = queue().getByRole('textbox', { name: 'Ссылка на трек' });
      if (viewport.height <= 490) {
        assert.equal(await requestForm.isVisible(), false);
        const toggle = queue().getByRole('button', { name: 'Добавить заявку' });
        await toggle.click();
        await requestForm.waitFor();
        await toggle.click();
        await requestForm.waitFor({ state: 'hidden' });
      } else {
        assert(await requestForm.isVisible());
      }
      const firstRecord = await queue().locator('.track-row').first().evaluate((row) => {
        const list = row.closest('.queue-scroll');
        const region = list.getBoundingClientRect();
        const record = row.getBoundingClientRect();
        return { listTop: region.top, listBottom: region.bottom, recordTop: record.top, recordBottom: record.bottom,
          scrollTop: list.scrollTop, height: innerHeight };
      });
      assert(firstRecord.recordBottom <= Math.min(firstRecord.listBottom, firstRecord.height), JSON.stringify(firstRecord));
      const compactFits = () => page.evaluate(() => {
        const dock = document.querySelector('.player-dock').getBoundingClientRect();
        const pane = document.querySelector('.main-layout.has-review .studio, .main-layout:not(.has-review) .queue-panel')
          .getBoundingClientRect();
        return document.documentElement.scrollWidth <= innerWidth && pane.right <= innerWidth &&
          pane.bottom <= dock.top && dock.bottom <= innerHeight;
      });
      assert(await compactFits());
      await queue().getByRole('button', { name: 'Оценка', exact: true }).click();
      assert.equal(await queue().isVisible(), false);
      assert(await review().getByRole('button', { name: 'Сохранить оценку' }).isVisible());
      assert(await compactFits());
      await review().getByRole('button', { name: 'Скрыть оценку' }).click();
      assert(await queue().isVisible());
      const screenshot = viewport.width === 390 ? process.env.TWITCHTUNE_TEST_MOBILE_SCREENSHOT : process.env.TWITCHTUNE_TEST_MINI_SCREENSHOT;
      if (screenshot) {
        const dismiss = page.getByRole('button', { name: 'Закрыть уведомление' });
        if (await dismiss.isVisible()) await dismiss.click();
        await page.screenshot({ path: screenshot });
      }
    }
    if (process.env.TWITCHTUNE_TEST_SCREENSHOT) {
      await page.setViewportSize({ width: 1100, height: 550 });
      const dismiss = page.getByRole('button', { name: 'Закрыть уведомление' });
      if (await dismiss.isVisible()) await dismiss.click();
      const viewer = page.getByRole('textbox', { name: 'Ник зрителя', exact: true });
      const enteredViewer = await viewer.inputValue();
      await viewer.clear();
      await viewer.blur();
      await page.screenshot({ path: process.env.TWITCHTUNE_TEST_SCREENSHOT });
      await viewer.fill(enteredViewer);
    }
    await page.setViewportSize({ width: 1365, height: 653 });

    await beat.click();
    await review().getByText('Грув', { exact: true }).first().waitFor();
    await review().getByRole('button', { name: 'Бит', exact: true }).click();
    assert.equal(await review().getByRole('checkbox', { name: 'Оценивать текст' }).count(), 0);
    for (const label of ['Мелодия', 'Грув', 'Ударные', 'Бас', 'Аранжировка', 'Сведение / мастеринг']) {
      await review().getByRole('slider', { name: label, exact: true }).fill('5');
    }
    await review().getByRole('button', { name: 'Сохранить оценку' }).click();
    await waitState(async () => (await (await fetch('/api/state')).json()).selected?.review?.mode === 'beat');
    const savedBeat = (await getState()).selected;
    assert.equal(savedBeat.rating, 58);
    await queue().getByRole('button', { name: 'Завершить', exact: true }).click();
    await openPage('История');
    await page.getByText('58/69', { exact: true }).waitFor();
    await page.getByRole('textbox', { name: 'Поиск в истории' }).fill('Грув');
    await page.getByRole('button', { name: /Грув.*web_tester/ }).click();
    await page.getByRole('button', { name: 'Вернуть в очередь', exact: true }).click();
    await waitState(async () => (await (await fetch('/api/state')).json()).queue.some((item) => item.review?.mode === 'beat'));

    await openPage('Зрители');
    await page.getByRole('button', { name: /web_tester.*3 заявок/ }).click();
    await page.getByRole('button', { name: 'Выдать VIP', exact: true }).last().click();
    await page.getByText('VIP · 3/3', { exact: true }).waitFor();

    await openPage('Настройки');
    const autoLyrics = page.getByRole('checkbox', { name: /Auto · искать текст/ });
    assert.equal((await getState()).preferences.autoLyrics, true);
    assert.ok(await autoLyrics.isChecked());
    await autoLyrics.uncheck();
    await waitState(async () => (await (await fetch('/api/state')).json()).preferences.autoLyrics === false);
    await autoLyrics.check();
    await waitState(async () => (await (await fetch('/api/state')).json()).preferences.autoLyrics === true);
    await page.getByText('VK Музыка', { exact: false }).first().waitFor();
    await page.getByRole('button', { name: 'Яндекс Музыка', exact: true }).click();
    await page.getByRole('heading', { name: 'ЯНДЕКС МУЗЫКА / ПРЯМАЯ ЗАГРУЗКА', exact: true }).waitFor();
    await page.getByRole('button', { name: /Горизонт/ }).click();
    assert.equal(await page.locator('.pixel-backdrop').getAttribute('data-scene'), 'horizon');
    const canvas = page.locator('.pixel-backdrop');
    const canvasArea = await canvas.boundingBox();
    await page.mouse.move(canvasArea.x + 25, canvasArea.y + 121);
    await page.waitForFunction(() => {
      const canvas = document.querySelector('.pixel-backdrop');
      const x = Math.floor(25 * canvas.width / canvas.clientWidth);
      const y = Math.floor(121 * canvas.height / canvas.clientHeight);
      const alpha = canvas.getContext('2d').getImageData(x, y, 1, 1).data[3];
      return alpha > 18 && getComputedStyle(canvas).pointerEvents === 'none';
    });
    const thumbColor = () => page.locator('.main-layout').evaluate((element) =>
      getComputedStyle(element, '::-webkit-scrollbar-thumb').backgroundColor);
    const defaultThumb = await thumbColor();
    assert.notEqual(defaultThumb, 'rgba(0, 0, 0, 0)');
    await page.getByRole('button', { name: 'Фиолетовый', exact: true }).click();
    assert.notEqual(await thumbColor(), defaultThumb);
    await page.getByRole('checkbox', { name: /Показывать/ }).uncheck();
    await waitState(async () => {
      const state = await (await fetch('/api/state')).json();
      return state.preferences.theme === 'violet' && state.preferences.scene === 'horizon' && !state.preferences.beat;
    });
    await review().getByRole('button', { name: 'Бит', exact: true }).waitFor({ state: 'hidden' });

    await openPage('Очередь');
    const deleteRhythm = queue().getByRole('button', { name: 'Удалить Ритм', exact: true });
    await deleteRhythm.click();
    const confirmation = page.getByRole('dialog', { name: 'Вы уверены, что хотите удалить?' });
    await confirmation.getByRole('button', { name: 'Нет', exact: true }).click();
    await confirmation.waitFor({ state: 'hidden' });
    await deleteRhythm.click();
    await confirmation.waitFor();
    assert.match(await confirmation.textContent(), /Ритм/);
    await confirmation.getByRole('button', { name: 'Да', exact: true }).click();
    await confirmation.waitFor({ state: 'hidden' });
    await queue().getByRole('button', { name: /Ритм.*web_tester/ }).waitFor({ state: 'hidden' });

    const longLink = 'https://music.yandex.ru/album/41312302/track/149619433?utm_medium=copy_link&ref_id=' + '0'.repeat(120);
    await page.getByRole('textbox', { name: 'Ссылка на трек' }).fill(longLink);
    await queue().getByRole('button', { name: 'Добавить', exact: true }).click();
    await queue().getByRole('button', { name: /^Трек Яндекс Музыки.*149619433/ }).click();
    await queue().getByText('Нужен вход Яндекс', { exact: true }).waitFor();
    assert.equal(await queue().getByRole('link', { name: 'Открыть в Яндексе' }).getAttribute('href'),
      'https://music.yandex.ru/album/41312302/track/149619433');
    assert(await queue().getByRole('button', { name: 'Проверить и повторить' }).isDisabled());

    const longTitle = 'A'.repeat(135);
    await page.getByRole('textbox', { name: 'Ник зрителя', exact: true }).fill('W'.repeat(90));
    await page.getByLabel('Файлы MP3').setInputFiles({ name: longTitle + '.mp3', mimeType: 'audio/mpeg', buffer: fixture });
    await review().getByText(longTitle, { exact: true }).waitFor();
    const reviewFits = () => page.evaluate(() => {
      const review = document.querySelector('.review');
      const inputs = review.querySelector('.review-inputs');
      const save = review.querySelector('.save-score').getBoundingClientRect();
      const dock = document.querySelector('.player-dock').getBoundingClientRect();
      return review.scrollWidth <= review.clientWidth + 2 && document.documentElement.scrollWidth <= innerWidth &&
        inputs.scrollWidth <= inputs.clientWidth + 1 && save.bottom <= dock.top &&
        [...inputs.querySelectorAll('.grade-slider, .review-target button, .comment textarea')].every(node => {
          const bounds = node.getBoundingClientRect();
          const left = inputs.getBoundingClientRect().left + inputs.clientLeft;
          return bounds.left >= left - 1 && bounds.right <= left + inputs.clientWidth + 1;
        });
    });
    for (const viewport of [{ width: 1365, height: 653 }, { width: 850, height: 540 },
      { width: 345, height: 410 }, { width: 390, height: 844 }]) {
      await page.setViewportSize(viewport);
      if (viewport.width <= 640) await queue().getByRole('button', { name: 'Оценка', exact: true }).click();
      await review().getByText(longTitle, { exact: true }).waitFor();
      assert(await reviewFits(), JSON.stringify({ viewport, widths: await review().locator('.review-inputs')
        .evaluate(el => [el.scrollWidth, el.clientWidth]) }));
      if (viewport.width <= 640) await review().getByRole('button', { name: 'Скрыть оценку' }).click();
    }
    await page.setViewportSize({ width: 1365, height: 653 });
    await page.getByRole('textbox', { name: 'Ник зрителя', exact: true }).fill('web_tester');
    await queue().getByRole('button', { name: 'Воспроизвести Сигнал', exact: true }).click();
    await player().getByRole('button', { name: 'Пауза', exact: true }).waitFor();
    await player().getByRole('slider', { name: 'Позиция воспроизведения' }).press('End');
    await waitState(async () => (await (await fetch('/api/state')).json()).history.some((row) => row.title === 'Сигнал'));
    const retagged = Buffer.concat([fixture, Buffer.from('TAG'), Buffer.alloc(125)]);
    await page.getByLabel('Файлы MP3').setInputFiles({ name: 'Сигнал снова.mp3', mimeType: 'audio/mpeg', buffer: retagged });
    const duplicate = queue().locator('.track-row').filter({
      has: page.getByRole('button', { name: 'Удалить Сигнал снова', exact: true }),
    });
    await duplicate.getByText('Уже прослушано', { exact: true }).waitFor();

    await openPage('Рейтинг');
    const ranking = page.getByRole('region', { name: 'Рейтинг', exact: true });
    await ranking.getByText('69/69', { exact: true }).waitFor();
    assert.equal(await ranking.locator('.rank-score').first().textContent(), '69/69');
    await ranking.getByRole('button', { name: 'Неделя', exact: true }).click();
    await ranking.getByText('58/69', { exact: true }).waitFor();
    await ranking.getByRole('button', { name: 'Месяц', exact: true }).click();
    await ranking.getByText('69/69', { exact: true }).waitFor();
    await ranking.getByRole('button', { name: 'Стрим', exact: true }).click();
    await ranking.getByRole('button', { name: 'Новый стрим', exact: true }).click();
    await ranking.getByRole('button', { name: 'Начать новый стрим', exact: true }).click();
    await ranking.getByText('За этот период пока нет оценок', { exact: true }).waitFor();
    await ranking.getByRole('button', { name: 'Неделя', exact: true }).click();
    await ranking.getByText('69/69', { exact: true }).waitFor();

    await page.setViewportSize({ width: 390, height: 844 });
    await ranking.getByRole('button', { name: /^Сигнал.*web_tester/ }).click();
    await review().getByRole('heading', { name: 'Оценка', exact: true }).waitFor();
    assert.equal(await reviewFits(), true);
    assert.deepEqual(errors, []);
    assert(!diagnostics().includes('Traceback'), diagnostics());

    await openPage('Настройки');
    await page.getByRole('button', { name: 'Завершить BREDIKTUNE' }).click();
    await new Promise((resolve, reject) => {
      if (child.exitCode !== null) { resolve(); return; }
      const timer = setTimeout(() => reject(new Error('BREDIKTUNE did not exit\n' + diagnostics())), 8000);
      child.once('exit', () => { clearTimeout(timer); resolve(); });
    });
    assert.equal(child.exitCode, 0, diagnostics());
  } finally {
    if (browser) await browser.close();
    if (child.exitCode === null && child.signalCode === null) {
      const exited = new Promise((resolve) => child.once('exit', resolve));
      child.kill();
      await exited;
    }
    await rm(profile, { recursive: true, force: true, maxRetries: 3 });
  }
});

test('opt-in audio, draft recovery after a process crash, and a shareable result', { timeout: 85000 }, async () => {
  const profile = await mkdtemp(join(tmpdir(), 'twitchtune-recovery-test-'));
  let runtime = engine(profile);
  let browser;
  async function stop() {
    const { child } = runtime;
    if (child.exitCode !== null || child.signalCode !== null) return;
    const exited = new Promise((resolve) => child.once('exit', resolve));
    child.kill();
    await exited;
  }
  try {
    browser = await chromium.launch({ headless: true, ...(process.platform === 'win32' ? { channel: 'chrome' } : {}) });
    const page = await browser.newPage({ viewport: { width: 1260, height: 790 }, acceptDownloads: true });
    page.setDefaultTimeout(10000);
    await page.addInitScript(() => {
      Object.defineProperty(navigator, 'clipboard', { value: {
        async writeText(value) { window.copiedCard = value; },
      } });
    });
    const state = () => page.evaluate(() => fetch('/api/state').then((response) => response.json()));
    const action = (body) => page.evaluate((body) => fetch('/api/action', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    }).then((response) => response.status), body);
    const waitState = (expression, arg) => page.waitForFunction(expression, arg);
    const heading = (name) => page.getByRole('heading', { name, exact: true });
    const tab = (name) => page.getByRole('navigation').getByRole('button', { name, exact: true }).click();
    const player = page.getByRole('region', { name: 'Плеер' });
    const review = page.getByRole('region', { name: 'Оценка' });
    const option = (name) => page.getByRole('checkbox', { name, exact: true });
    await page.goto(await runtime.ready);
    await heading('Очередь').waitFor();
    const { preferences } = await state();
    for (const key of ['normalization', 'recovery', 'shareCards']) assert.equal(preferences[key], false);
    await tab('Настройки');
    for (const name of ['Выравнивание громкости и лимитер', 'Восстанавливать позицию и черновики оценок', 'Карточки результатов']) {
      assert.equal(await option(name).isChecked(), false);
      await option(name).check();
    }
    await waitState(async () => {
      const prefs = (await (await fetch('/api/state')).json()).preferences;
      return prefs.normalization && prefs.recovery && prefs.shareCards;
    });
    await tab('Очередь');
    await page.getByLabel('Файлы MP3').setInputFiles({ name: 'Тест восстановления.mp3', mimeType: 'audio/mpeg', buffer: fixture });
    await page.getByRole('button', { name: 'Воспроизвести Тест восстановления', exact: true }).click();
    await player.getByRole('button', { name: 'Пауза', exact: true }).click();
    assert.equal(await action({ action: 'seek', position: 3400 }), 202);
    await waitState(async () => (await (await fetch('/api/state')).json()).player.position === 3400);
    await review.getByRole('button', { name: 'Бит', exact: true }).click();
    await review.getByRole('slider', { name: 'Мелодия', exact: true }).fill('5');
    await review.getByRole('textbox', { name: 'Комментарий', exact: true }).fill('Черновик до сбоя');
    const id = (await state()).now.id;
    await waitState(async (id) => {
      const draft = (await (await fetch('/api/state')).json()).drafts[id];
      return draft?.beat?.melody === 5 && draft.comment === 'Черновик до сбоя';
    }, id);
    assert.equal(await review.getByRole('button', { name: 'Поделиться оценкой' }).count(), 0);
    await stop();

    runtime = engine(profile);
    await page.goto(await runtime.ready);
    await heading('Очередь').waitFor();
    await player.getByText('Позиция восстановлена', { exact: true }).waitFor();
    const recovered = await state();
    assert.equal(recovered.now.id, id);
    assert.equal(recovered.player.playing, false);
    assert.equal(recovered.player.position, 3400);
    assert.equal(recovered.drafts[id]?.comment, 'Черновик до сбоя');
    await page.waitForFunction(() => [...document.querySelectorAll('textarea')].some(
      (field) => field.value === 'Черновик до сбоя'));
    assert.equal(await review.getByRole('textbox', { name: 'Комментарий', exact: true }).inputValue(), 'Черновик до сбоя');
    assert.equal(await review.getByRole('slider', { name: 'Мелодия', exact: true }).inputValue(), '5');
    await player.getByRole('button', { name: 'Воспроизвести', exact: true }).click();
    await waitState(async () => (await (await fetch('/api/state')).json()).player.position > 3400);
    await player.getByRole('button', { name: 'Пауза', exact: true }).click();
    for (const label of ['Грув', 'Ударные', 'Бас', 'Аранжировка', 'Сведение / мастеринг']) {
      await review.getByRole('slider', { name: label, exact: true }).fill('5');
    }
    await review.getByRole('button', { name: 'Сохранить оценку', exact: true }).click();
    await review.getByRole('button', { name: 'Поделиться оценкой' }).click();
    assert.equal((await state()).drafts[id], undefined);
    const card = page.getByRole('dialog', { name: 'Карточка результата', exact: true });
    await card.getByText('58/69', { exact: true }).waitFor();
    await card.getByText('Черновик до сбоя', { exact: true }).waitFor();
    await card.getByText('Мелодия', { exact: true }).waitFor();
    await card.getByRole('textbox', { name: 'Ссылка на запись' }).fill('https://example.com/song');
    assert.equal(await card.getByRole('link').getAttribute('href'), 'https://example.com/song');
    await card.getByRole('button', { name: 'Копировать результат' }).click();
    const copied = await page.evaluate(() => window.copiedCard);
    assert.match(copied, /Мелодия — 5\/6/);
    assert.match(copied, /https:\/\/example.com\/song/);
    const waitDownload = page.waitForEvent('download');
    await card.getByRole('button', { name: 'Скачать PNG' }).click();
    const download = await waitDownload;
    assert.match(download.suggestedFilename(), /\.png$/);
    const png = await readFile(await download.path());
    assert.equal(png.subarray(1, 4).toString(), 'PNG');
    await card.getByRole('button', { name: 'Закрыть', exact: true }).click();
    await tab('Настройки');
    await option('Восстанавливать позицию и черновики оценок').uncheck();
    await option('Карточки результатов').uncheck();
    await waitState(async () => {
      const prefs = (await (await fetch('/api/state')).json()).preferences;
      return !prefs.recovery && !prefs.shareCards;
    });
    assert.equal(await review.getByRole('button', { name: 'Поделиться оценкой' }).count(), 0);
  } finally {
    if (browser) await browser.close();
    await stop();
    await rm(profile, { recursive: true, force: true, maxRetries: 6 });
  }
});

test('drop MP3 files and reorder the queue without interrupting playback', { timeout: 60000 }, async () => {
  const profile = await mkdtemp(join(tmpdir(), 'twitchtune-queue-test-'));
  const { child, ready, diagnostics } = engine(profile);
  let browser;
  try {
    const url = await ready;
    browser = await chromium.launch({ headless: true, ...(process.platform === 'win32' ? { channel: 'chrome' } : {}) });
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    page.setDefaultTimeout(9000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(url);
    await page.getByLabel('Ник зрителя').fill('drag_viewer');
    const dataTransfer = await page.evaluateHandle(bytes => {
      const transfer = new DataTransfer();
      for (const name of ['Один.mp3', 'лишний.txt', 'Два.MP3', 'Три.mp3']) {
        transfer.items.add(new File([new Uint8Array(bytes)], name));
      }
      return transfer;
    }, [...fixture]);
    await page.dispatchEvent('.app-header', 'dragover', { dataTransfer });
    await page.locator('.mp3-drop').waitFor();
    await page.dispatchEvent('.app-header', 'drop', { dataTransfer });
    await page.locator('.mp3-drop').waitFor({ state: 'hidden' });
    await page.getByRole('alert').filter({ hasText: '3 из 4' }).waitFor();
    const button = name => page.getByRole('button', { name, exact: true });
    await button('Закрыть уведомление').click();
    const rows = page.locator('.queue-scroll .track-row');
    const order = titles => page.waitForFunction(expected =>
      [...document.querySelectorAll('.queue-scroll .track-title strong')].map(el => el.textContent).join() === expected, titles);
    const state = () => page.evaluate(() => fetch('/api/state').then(r => r.json()));
    await order('Один,Два,Три');
    assert((await state()).queue.every(row => row.viewer === 'drag_viewer'));
    assert(await button('Поднять Один').isDisabled());
    assert(await button('Опустить Три').isDisabled());
    await button('Опустить Один').click();
    await order('Два,Один,Три');
    await button('Поднять Один').click();
    await order('Один,Два,Три');
    await button('Воспроизвести Два').click();
    await button('Пауза').waitFor();
    const before = await state();
    const last = rows.last();
    await rows.first().locator('.track-grip').dragTo(last, {
      targetPosition: { x: 100, y: (await last.boundingBox()).height - 5 },
    });
    await order('Два,Три,Один');
    await last.locator('.track-select').dragTo(rows.first(), { targetPosition: { x: 100, y: 5 } });
    await order('Один,Два,Три');
    const after = await state();
    assert.equal(after.selected.id, before.selected.id);
    assert.equal(after.currentId, before.currentId);
    assert(after.player.playing);
    const player = page.getByRole('region', { name: 'Плеер', exact: true });
    const slider = player.getByRole('slider', { name: 'Позиция воспроизведения' });
    await slider.press('End');
    await player.getByText('На паузе', { exact: true }).waitFor();
    await page.waitForFunction(async () => {
      const { player } = await (await fetch('/api/state')).json();
      return player.ended && !player.playing && player.position === 0;
    });
    const ended = await state();
    assert.equal(ended.currentId, before.currentId);
    assert.equal(ended.now.title, 'Два');
    await page.waitForFunction(() => document.querySelector('.timeline input').value === '0');
    assert.equal(ended.queue[1].status, 'Ждёт оценки');
    assert.equal(ended.queue[0].status, 'Готово');
    await button('Воспроизвести').click();
    await button('Пауза').waitFor();
    assert.equal((await state()).currentId, before.currentId);
    await slider.press('End');
    await button('Следующий трек').click();
    await page.waitForFunction(async () => {
      const s = await (await fetch('/api/state')).json();
      return s.player.playing && s.now?.title === 'Один';
    });
    await player.getByText('Один', { exact: true }).waitFor();
    await button('Пауза').waitFor();
    await rows.first().locator('.track-select').click();
    await page.locator('.queue-selected').getByText('Один', { exact: true }).waitFor();
    await button('Завершить').click();
    await player.getByText('На паузе', { exact: true }).waitFor();
    const finished = await state();
    assert.equal(finished.now.title, 'Один');
    assert.equal(finished.queue[2].status, 'Готово');
    await page.setViewportSize({ width: 360, height: 720 });
    assert(await rows.first().evaluate(row => row.scrollWidth <= row.clientWidth && row.getBoundingClientRect().right <= innerWidth));
    assert.deepEqual(errors, []);
    assert(!diagnostics().includes('Traceback'), diagnostics());
  } finally {
    if (browser) await browser.close();
    if (child.exitCode === null && child.signalCode === null) {
      const exited = new Promise(resolve => child.once('exit', resolve));
      child.kill();
      await exited;
    }
    await rm(profile, { recursive: true, force: true, maxRetries: 6 });
  }
});
