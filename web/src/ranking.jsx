import React, { useState } from 'react';
import { AudioLines, Play, Trophy } from 'lucide-react';
import { Artwork, Button, Empty, IconButton } from './ui';
import { rating, trackName } from './model';
import { rankedRows, rankingPeriod } from './ranking.js';

const periods = { stream: 'Стрим', week: 'Неделя', month: 'Месяц' };
const day = new Intl.DateTimeFormat('ru', { day: 'numeric', month: 'long' });
const dateTime = new Intl.DateTimeFormat('ru', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });

export function Ranking({ state, action, onSelect }) {
  const [period, setPeriod] = useState('stream');
  const [confirm, setConfirm] = useState(false);
  const [limit, setLimit] = useState(60);
  const range = rankingPeriod(period, state.ranking.streamStart);
  const rows = rankedRows([...state.queue, ...state.history], range);
  const rangeText = period === 'stream'
    ? 'С ' + dateTime.format(new Date(range.start * 1000))
    : day.format(new Date(range.start * 1000)) + ' – ' + day.format(new Date(range.end * 1000 - 1));

  return <section className="panel library-page ranking-page" aria-label="Рейтинг">
    <div className="section-heading"><div><h1>Рейтинг</h1><p>{rangeText}</p></div><span className="count">{rows.length}</span></div>
    <div className="ranking-toolbar">
      <div className="segment ranking-periods" aria-label="Период рейтинга">
        {Object.entries(periods).map(([id, label]) => <Button key={id} aria-pressed={period === id}
          onClick={() => { setPeriod(id); setConfirm(false); setLimit(60); }}>{label}</Button>)}
      </div>
      {period === 'stream' && <Button className="new-stream" onClick={() => setConfirm((value) => !value)}
        aria-expanded={confirm}>Новый стрим</Button>}
    </div>
    {confirm && <div className="stream-confirm">
      <p>Рейтинг нового стрима начнётся с этого момента. Рейтинги недели и месяца сохранят оценки.</p>
      <div className="control-row"><Button kind="primary" onClick={() => { action('new-stream'); setConfirm(false); }}>
        Начать новый стрим
      </Button><Button onClick={() => setConfirm(false)}>Отмена</Button></div>
    </div>}
    {rows.length ? <ol className="ranking-list">
      {rows.slice(0, limit).map((row, index) => <li key={row.id} className={'rank-row ' + (index === 0 ? 'rank-first' : '')}>
        <span className="rank-place" aria-label={'Место ' + (index + 1)}>{index === 0 ? <Trophy size={17} /> : index + 1}</span>
        <div className="track-entry">
          <Artwork row={row} />
          <button type="button" className="track-select" aria-pressed={state.selected?.id === row.id} onClick={() => onSelect(row)}>
            <span className="track-title"><strong title={row.title}>{trackName(row)}</strong>
              <span>{[row.artist, row.viewer, row.review?.mode === 'beat' ? 'Бит' : null].filter(Boolean).join(' · ')}</span></span>
          </button>
        </div>
        <span className="rank-score">{rating(row)}</span>
        <IconButton icon={state.now?.id === row.id ? AudioLines : Play} label={'Воспроизвести ' + trackName(row)}
          disabled={!row.playable} onClick={() => action('play', { id: row.id })} />
      </li>)}
    </ol> : <Empty title="За этот период пока нет оценок" body="Здесь появятся записи с сохранёнными оценками." icon={Trophy} />}
    {rows.length > limit && <Button className="load-more" onClick={() => setLimit(limit + 60)}>Показать ещё</Button>}
  </section>;
}
