import React, { useState } from 'react';
import { Copy, Download, ExternalLink, Star } from 'lucide-react';
import { rating, trackName } from './model';
import { Button, Modal } from './ui';

function publicLink(value) {
  try {
    const url = new URL(value);
    if (url.protocol === 'https:' && !url.username && !url.password) return url.href;
  } catch { /* The link field is optional. */ }
  return '';
}

function resultFor(row, criteria, link) {
  const review = row.review;
  const mode = row.source === 'Альбом' ? 'Альбом' : review?.mode === 'beat' ? 'Бит' : 'Трек';
  const scores = review && criteria[review.mode === 'beat' ? 'beat' : 'track'].flatMap(([key, label]) =>
    key === 'text' && !review.text_enabled ? [[label, 'Без оценки']] : [[label, review.scores[key] + '/6']]);
  return { title: trackName(row), artist: row.artist, mode, total: rating(row), scores: scores || [],
    comment: row.comment?.trim(), link };
}

function messageFor(result) {
  return [
    [result.artist, result.title].filter(Boolean).join(' — '),
    result.mode + ' · ' + result.total,
    ...result.scores.map(([label, score]) => label + ' — ' + score),
    result.comment, result.link,
  ].filter(Boolean).join('\n');
}

function wrap(context, text, width) {
  const lines = [];
  let line = '';
  for (const word of text.trim().split(/\s+/u)) {
    const combined = line ? line + ' ' + word : word;
    if (context.measureText(combined).width <= width) {
      line = combined;
      continue;
    }
    if (line) lines.push(line);
    line = '';
    for (const character of word) {
      if (context.measureText(line + character).width > width) {
        lines.push(line);
        line = '';
      }
      line += character;
    }
  }
  if (line) lines.push(line);
  return lines;
}

function resultPng(result, theme) {
  return new Promise((resolve, reject) => {
    const width = 920, padding = 54;
    const canvas = document.createElement('canvas');
    canvas.width = width;
    const context = canvas.getContext('2d');
    if (!context) {
      reject(new Error('Не удалось создать изображение.'));
      return;
    }
    const entries = [
      ['TwitchTune', 24, theme.accent, 700, 19],
      [result.title, 47, '#f5f3fa', 700, 8],
      [result.artist, 26, '#c6c2ce', 400, 12],
      [result.mode + ' · ' + result.total, 42, theme.accent, 700, 21],
      ...result.scores.map(([label, score]) => [label + '  ·  ' + score, 27, '#f5f3fa', 500, 3]),
      [result.comment, 27, '#f5f3fa', 400, 20, 18],
      [result.link, 20, theme.accent, 500, 3, 11],
    ].filter(([text]) => text);
    function font(size, weight) {
      return weight + ' ' + size + 'px "Segoe UI", sans-serif';
    }
    const layout = entries.map(([text, size, color, weight, after, before = 0]) => {
      context.font = font(size, weight);
      return { lines: wrap(context, text, width - padding * 2), size, color, font: context.font,
        height: Math.ceil(size * 1.36), before, after };
    });
    canvas.height = padding * 2 + layout.reduce((total, item) =>
      total + item.lines.length * item.height + item.before + item.after, 0);
    context.fillStyle = theme.background;
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.fillStyle = theme.surface;
    context.beginPath();
    context.roundRect(16, 16, canvas.width - 32, canvas.height - 32, 26);
    context.fill();
    context.fillStyle = theme.accent;
    context.fillRect(padding, 30, 64, 4);
    context.textBaseline = 'top';
    let top = padding;
    for (const { lines, font: family, color, before, after, height } of layout) {
      top += before;
      context.font = family;
      context.fillStyle = color;
      for (const line of lines) {
        context.fillText(line, padding, top);
        top += height;
      }
      top += after;
    }
    canvas.toBlob((blob) => blob ? resolve(blob) : reject(new Error('Не удалось записать PNG.')), 'image/png');
  });
}

export function ResultCard({ row, criteria, theme, onClose }) {
  const [link, setLink] = useState(row.sourceUrl || '');
  const [notice, setNotice] = useState('');
  const url = publicLink(link.trim());
  const invalid = !!link.trim() && !url;
  const result = resultFor(row, criteria, url);

  async function savePng() {
    try {
      const blob = await resultPng(result, theme);
      const download = document.createElement('a');
      const object = URL.createObjectURL(blob);
      download.href = object;
      download.download = 'TwitchTune — ' + result.title.replace(/[<>:"/\\|?*\u0000-\u001f]/gu, '_').slice(0, 80) + '.png';
      download.click();
      setTimeout(() => URL.revokeObjectURL(object), 3000);
      setNotice('PNG готов.');
    } catch (error) {
      setNotice(error.message || 'Не удалось скачать карточку.');
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(messageFor(result));
      setNotice('Результат скопирован.');
    } catch {
      setNotice('Не удалось скопировать результат. Скачай PNG или выдели текст карточки.');
    }
  }

  return <Modal title="Карточка результата" onClose={onClose} wide>
    <article className="result-card">
      <div className="result-heading">
        <div><span>{result.mode}</span><h3>{result.title}</h3>{result.artist && <p>{result.artist}</p>}</div>
        <strong className="result-total"><Star size={17} aria-hidden="true" />{result.total}</strong>
      </div>
      {result.scores.length ? <dl className="result-scores">{result.scores.map(([label, score]) =>
        <div key={label}><dt>{label}</dt><dd>{score}</dd></div>)}</dl>
        : <p className="control-text">У этой оценки сохранён только итоговый балл.</p>}
      {result.comment && <p className="result-comment">{result.comment}</p>}
      {result.link && <a className="result-link" href={result.link} target="_blank" rel="noreferrer">
        <ExternalLink size={14} aria-hidden="true" />{result.link}</a>}
    </article>
    <label className="control-field"><span>Ссылка на запись</span>
      <input type="url" value={link} maxLength={2048} placeholder="https://…" aria-invalid={invalid}
        onChange={(event) => { setLink(event.target.value); setNotice(''); }} />
    </label>
    {invalid ? <p className="control-text" role="status">Вставь ссылку, начинающуюся с https://.</p> :
      !url && <p className="control-text">Для локального файла можно добавить публичную ссылку вручную.</p>}
    <div className="control-row">
      <Button kind="primary" icon={Download} onClick={savePng} disabled={invalid}>Скачать PNG</Button>
      <Button icon={Copy} onClick={copy} disabled={invalid}>Копировать результат</Button>
    </div>
    {notice && <p className="control-text" role="status">{notice}</p>}
  </Modal>;
}
