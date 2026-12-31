import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { AudioLines, BookOpen, CircleCheck, Ellipsis, ExternalLink, FileText,
  LoaderCircle, Music2, Pause, Play, RotateCcw, Share2, Square, SkipBack, SkipForward, SlidersHorizontal, Sparkles, Volume2, X } from 'lucide-react';
import { Artwork, Button, Empty, IconButton, Modal } from './ui';
import { clock, draftFor, rating, totalScore, trackName } from './model';
import { playbackAnchor, playbackPosition } from './playback-clock';
import { SpectrumMeter } from './spectrum';
import { Transcript } from './transcript';
import { lirikSections } from './lirik';

function LirikText({ text }) {
  const sections = useMemo(() => lirikSections(text), [text]);
  return sections.map(({ heading, artist, stanzas }, index) =>
    <span key={index} className="lirik-section">
      {heading && <span className="lirik-heading" role="heading" aria-level={3}>
        <strong>{heading}</strong>{artist && <span>{artist}</span>}
      </span>}
      {stanzas.map((lines, stanza) => <span className="lirik-stanza" key={stanza}>
        {lines.map((line, i) => <span className="lirik-line" key={i}>{line}</span>)}
      </span>)}
    </span>);
}

function WaveBars({ peaks, className }) {
  const path = useMemo(() => peaks.map((peak, index) => {
    const half = 1.4 + peak * 12;
    return `M${index * 3 + 1.5} ${15 - half}v${half * 2}`;
  }).join(' '), [peaks]);
  return <svg className={className} viewBox={`0 0 ${peaks.length * 3} 30`} preserveAspectRatio="none" aria-hidden="true">
    <path d={path} fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
  </svg>;
}

function PlayerRange({ value, max, label, onCommit, tolerance = 0, peaks, live = false }) {
  const [drag, setDrag] = useState(null);
  const [pending, setPending] = useState(null);
  const slider = useRef(null);
  const volume = useRef({ sending: false, next: null });
  const commitRef = useRef(onCommit);
  useEffect(() => { commitRef.current = onCommit; }, [onCommit]);
  const liveInput = React.useCallback(async (next) => {
    setPending(next);
    const current = volume.current;
    current.next = next;
    if (current.sending) return;
    current.sending = true;
    try {
      while (current.next !== null) {
        const latest = current.next;
        current.next = null;
        await commitRef.current(latest);
      }
    } finally {
      current.sending = false;
    }
  }, []);
  useEffect(() => {
    if (!live || !slider.current) return;
    const input = slider.current;
    const wheel = (event) => {
      if (!event.deltaY || event.ctrlKey) return;
      event.preventDefault();
      const next = Math.max(0, Math.min(max, Number(input.value) - Math.sign(event.deltaY) * 2));
      if (next !== Number(input.value)) liveInput(next);
    };
    input.addEventListener('wheel', wheel, { passive: false });
    return () => input.removeEventListener('wheel', wheel);
  }, [live, liveInput, max]);
  useEffect(() => {
    if (pending !== null && Math.abs(value - pending) <= tolerance) setPending(null);
  }, [value, pending, tolerance]);
  useEffect(() => {
    if (pending === null) return;
    const timeout = window.setTimeout(() => setPending(null), 2200);
    return () => clearTimeout(timeout);
  }, [pending]);
  const shown = drag ?? pending ?? value;
  function commit(next) {
    setDrag(null);
    if (next !== value && next !== pending) {
      setPending(next);
      onCommit(next);
    }
  }
  const progress = Math.max(0, Math.min(100, shown * 100 / (max || 1))) + '%';
  const input = <input ref={slider} className="player-range" type="range" aria-label={label} disabled={max <= 0}
    min={0} max={Math.max(1, max)} value={Math.min(shown, max || 1)}
    style={{ '--progress': progress }}
    onChange={(event) => {
      const next = Number(event.target.value);
      if (live) liveInput(next);
      else setDrag(next);
    }}
    onPointerUp={(event) => { if (!live) commit(Number(event.currentTarget.value)); }}
    onPointerCancel={() => setDrag(null)}
    onKeyUp={(event) => {
      if (!live && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown'].includes(event.key)) {
        commit(Number(event.currentTarget.value));
      }
    }} onBlur={() => { if (drag !== null) commit(drag); }} />;
  if (!peaks?.length) return input;
  return <div className="waveform-seek" style={{ '--progress': progress }}>
    <WaveBars peaks={peaks} className="waveform-track" />
    <WaveBars peaks={peaks} className="waveform-played" />
    <i className="waveform-playhead" aria-hidden="true" />
    {input}
  </div>;
}

function Timeline({ player, action }) {
  const anchor = useRef(null);
  const [position, setPosition] = useState(player.position);
  const { duration, playing, position: measured, transportRevision } = player;
  useEffect(() => {
    const time = performance.now();
    anchor.current = playbackAnchor(anchor.current, { duration, position: measured, playing, transportRevision }, time);
    setPosition(Math.round(playbackPosition(anchor.current, time)));
  }, [duration, measured, playing, transportRevision]);

  useEffect(() => {
    if (!playing) return;
    let frame;
    function tick(time) {
      if (anchor.current) setPosition(Math.round(playbackPosition(anchor.current, time)));
      frame = requestAnimationFrame(tick);
    }
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing]);

  return <div className="timeline">
    <span>{clock(position / 1000)}</span>
    <PlayerRange value={position} max={duration} tolerance={480}
      peaks={player.waveform} label="Позиция воспроизведения"
      onCommit={(next) => action('seek', { position: next })} />
    <span>{clock(duration / 1000)}</span>
  </div>;
}

export function Player({ state, action, showLyrics, spectrum, accent }) {
  const { now, player, queue, albumIndex, currentId } = state;
  const playing = player.playing;
  const ready = queue.some((row) => row.playable && row.status === 'Готово');
  return <section className="player panel" aria-label="Плеер">
    <h2 className="sr-only">Плеер</h2>
    <div className="player-record">
      <Artwork row={now} className="player-art" />
      <div className="record-name">
        <span className={'dock-state ' + (playing ? 'live' : '')}>
          {player.preparing ? 'Выравниваем громкость…' : playing ? 'Сейчас играет' :
            player.restored ? 'Позиция восстановлена' : now ? 'На паузе' : 'Плеер'}
        </span>
        <strong title={now ? trackName(now) : ''}>{now ? trackName(now) : 'Ничего не играет'}</strong>
        <span title={player.preparationError || undefined}>{player.preparationError ||
          (now ? [now.artist, now.viewer && 'от ' + now.viewer].filter(Boolean).join(' · ') :
            player.message || 'Выбери готовую запись в очереди')}</span>
        {now?.album_position > 0 && <span>Трек в альбоме · {albumIndex + 1}</span>}
      </div>
      <SpectrumMeter spectrum={spectrum} tint={accent} />
    </div>
    <Timeline key={(now?.id || 'idle') + (player.ended ? '-ended' : '')} player={player} action={action} />
    <div className="transport">
      <div className="transport-buttons">
        <IconButton icon={SkipBack} label="Предыдущий трек" disabled={player.preparing || !now && !ready}
          onClick={() => action('previous')} />
        <IconButton icon={player.preparing ? X : playing ? Pause : Play}
          label={player.preparing ? 'Отменить подготовку' : playing ? 'Пауза' : 'Воспроизвести'}
          kind="primary" className="play-button" disabled={!player.preparing && !currentId && !ready && !state.selected?.playable}
          onClick={() => action('toggle')} />
        <IconButton icon={SkipForward} label={player.ended ? 'Следующий трек' : 'Пропустить и перейти дальше'} disabled={player.preparing || !now && !ready}
          onClick={() => action('next')} />
      </div>
    </div>
    <div className="volume"><Volume2 size={16} aria-hidden="true" />
      <PlayerRange value={player.volume} max={100} label="Громкость" live onCommit={(value) => action('volume', { value })} />
    </div>
    {now && <div className="player-extra">
      <Button icon={BookOpen} kind="secondary" onClick={() => showLyrics(now)} title={player.lyricsStatus}>
        {player.lyricsLabel === 'Ищем текст…' ? 'Текст песни' : player.lyricsLabel === 'Текста нет' ? 'Добавить текст' : player.lyricsLabel}
      </Button>
      {now.source === 'SoundCloud' && <Button icon={FileText} kind="subtle" onClick={() => action('description', { id: now.id })}>
        Описание
      </Button>}
    </div>}
  </section>;
}

export function Review({ row, state, action, showLyrics, onShare, onClose }) {
  const restoredDraft = state.preferences.recovery ? state.drafts?.[row.id] : null;
  const [draft, setDraft] = useState(() => restoredDraft || draftFor(row));
  const edits = useRef(draft);
  const touched = useRef(false);
  useEffect(() => {
    if (restoredDraft && !touched.current) {
      edits.current = restoredDraft;
      setDraft(restoredDraft);
    }
  }, [restoredDraft]);
  const [saved, setSaved] = useState(false);
  const beatAvailable = state.preferences.beat && row?.source !== 'Альбом' && !row?.album_id;
  const mode = beatAvailable ? draft.mode : 'track';
  const criteria = state.criteria[mode];
  const scores = draft[mode];
  const maximum = state.preferences.maximum || 66;
  const total = totalScore(criteria, scores, mode === 'beat' || draft.textEnabled, maximum);
  const archiveGrade = rating(row);
  const reviewTitle = trackName(row);
  const reviewInfo = [row?.viewer, archiveGrade && 'Сохранено ' + archiveGrade, row?.review?.mode === 'beat' && 'Бит']
    .filter(Boolean).join(' · ');
  const set = (name, value) => {
    setSaved(false);
    touched.current = true;
    const next = { ...edits.current, [name]: value };
    edits.current = next;
    setDraft(next);
    if (state.preferences.recovery) action('draft', { id: row.id, draft: next });
  };
  function save(event) {
    event.preventDefault();
    if (total === null || !row) return;
    action('rate', { id: row.id, mode, scores, textEnabled: draft.textEnabled, comment: draft.comment });
    setSaved(true);
  }
  return <section className="panel review" aria-label="Оценка">
    <div className="panel-bar"><h2><SlidersHorizontal /> Оценка</h2>
      <div className="rating-header-actions">
        <div className="review-total" style={{ '--score-fill': (total === null ? 0 : total / maximum * 100) + '%' }}>
          <b>{total ?? '—'}</b><span> / {maximum}</span>
        </div>
        {state.preferences.shareCards && archiveGrade &&
          <IconButton icon={Share2} label="Поделиться оценкой" kind="subtle" onClick={() => onShare(row)} />}
        <IconButton icon={X} label="Скрыть оценку" kind="subtle" onClick={onClose} />
      </div>
    </div>
    {row ? <form className="review-form" onSubmit={save}>
      <div className="review-inputs">
      <div className="review-target"><div><strong title={reviewTitle}>{reviewTitle}</strong>
        <span title={reviewInfo}>{reviewInfo}</span></div>
        {mode === 'track' && row.source !== 'Альбом' && row.id !== state.now?.id &&
          <IconButton icon={BookOpen} label="Текст песни" onClick={() => showLyrics(row)} />}
      </div>
      <div className="review-mode">
        {beatAvailable && <div className="segment" aria-label="Что оцениваем">
          <Button icon={Music2} aria-pressed={mode === 'track'} onClick={() => set('mode', 'track')}>Трек</Button>
          <Button icon={AudioLines} aria-pressed={mode === 'beat'} onClick={() => set('mode', 'beat')}>Бит</Button>
        </div>}
        {mode === 'track' && <label className="check-row"><input type="checkbox" checked={draft.textEnabled}
          aria-label="Оценивать текст" onChange={(event) => set('textEnabled', event.target.checked)} />
          <span className="review-check-full">Оценивать текст</span>
          <span className="review-check-short" aria-hidden="true">Текст</span>
        </label>}
      </div>
      <div className="criteria">
        {criteria.map(([key, title]) => {
          const disabled = key === 'text' && !draft.textEnabled;
          return <div className={'criterion ' + (disabled ? 'disabled' : '')} key={key}>
            <span id={'criterion-' + key}>{title}</span>
            <div className="grade-slider">
              <input type="range" min="1" max="6" step="1" disabled={disabled}
                aria-labelledby={'criterion-' + key} aria-valuetext={scores[key] ? scores[key] + ' из 6' : 'Без оценки'}
                style={{ '--fill': ((scores[key] || 1) - 1) * 20 + '%' }} value={scores[key] || 1}
                onClick={e => { if (!edits.current[mode][key]) set(mode, { ...edits.current[mode], [key]: +e.currentTarget.value }); }}
                onKeyDown={e => { if (e.key === 'Home' || e.key === 'ArrowLeft' && !scores[key]) set(mode, { ...scores, [key]: 1 }); }}
                onChange={e => set(mode, { ...edits.current[mode], [key]: +e.currentTarget.value })} />
              <output>{disabled ? '—' : scores[key] || '–'}</output>
            </div>
          </div>;
        })}
      </div>
      <label className="control-field comment"><span>Комментарий</span><textarea value={draft.comment}
        onChange={(event) => set('comment', event.target.value)} rows={2} maxLength={2000}
        placeholder="Что стоит отметить в этой записи" /></label>
      </div>
      <Button type="submit" kind="primary" className="save-score" icon={CircleCheck} disabled={total === null}>
        {saved && row.rating === total ? 'Оценка сохранена' : 'Сохранить оценку'}
      </Button>
    </form> : <Empty icon={SlidersHorizontal} title="Выбери запись" body="Открой трек из очереди или истории, чтобы оценить его." />}
  </section>;
}

function safeExternal(value) {
  try {
    const parsed = new URL(value);
    if (parsed.protocol === 'https:' && !parsed.username && !parsed.password) return parsed.href;
  } catch { /* unavailable */ }
  return '';
}

export function Lyrics({ toast, row, data, action, gemini, lyricsIndex, onClose, onConfigure, job, position }) {
  const [transcript, setTranscript] = useState(job?.busy && job.id === row.id);
  const [artist, setArtist] = useState(row.artist || '');
  const [title, setTitle] = useState(trackName(row));
  const [manual, setManual] = useState('');
  const [edited, setEdited] = useState(false);
  const [editing, setEditing] = useState(false);
  const [refine, setRefine] = useState(false);
  const [more, setMore] = useState(false);
  const [selection, setSelection] = useState(null);
  const view = data?.id === row.id && data.generation > (row.previousLyricsGeneration ?? 0) ? data : null;
  const [adjustedSize, setFontSize] = useState(null);
  const fontSize = adjustedSize ?? view?.reading?.fontSize ?? 16;
  const lyricsText = useRef(null);
  useEffect(() => {
    if (view) {
      setArtist(view.artist || '');
      setTitle(view.title || trackName(row));
    }
  }, [view?.id, view?.artist, view?.title]);
  useEffect(() => {
    if (view && !edited) setManual(view.manual);
  }, [view?.manual, edited]);
  useEffect(() => setSelection(null), [view?.preferred, view?.manual]);
  const records = view?.records || [];
  const result = records.find((record) => record.key === (selection ?? view?.preferred)) ||
    records.find((record) => record.recommended && !record.needsVerification) ||
    records.find((record) => record.recommended);
  const savedScroll = result?.key === view?.reading?.key ? view?.reading?.scrollTop : 0;
  useLayoutEffect(() => {
    if (lyricsText.current) lyricsText.current.scrollTop = savedScroll || 0;
  }, [view?.id, result?.key, savedScroll, editing]);
  const reading = () => ({ fontSize, key: result?.key,
    scrollTop: Math.round(lyricsText.current?.scrollTop ?? savedScroll ?? 0) });
  const source = safeExternal(result?.sourceUrl);
  const isLirik = /^(?:www\.)?lirik\.web\.id$/i.test(result?.source) ||
    /^https?:\/\/(?:www\.)?lirik\.web\.id\//i.test(source || '');
  const lookup = { id: row.id, artist, title };
  const autoBusy = job?.id === row.id && job.auto && job.busy;
  const autoDone = job?.id === row.id && job.auto && job.completed;
  const usedKey = job?.id === row.id && job.online?.used;
  const background = Boolean(job?.id === row.id && job.background);
  const previousBackground = useRef(false);
  const firstView = useRef(true);
  useEffect(() => {
    if (!view) return;
    if (!editing && (firstView.current || previousBackground.current !== background)) {
      if (background || (view.transcript && !view.preferred && !view.manual && !result)) {
        setTranscript(true);
      } else if (previousBackground.current && result) {
        setSelection(null);
        setTranscript(false);
      }
    }
    previousBackground.current = Boolean(background);
    firstView.current = false;
  }, [Boolean(view), Boolean(background), view?.generation]);
  useEffect(() => {
    if (usedKey) {
      setSelection(null);
      setEditing(false);
      setTranscript(false);
    } else if (autoDone && autoDone === view?.generation) {
      setTranscript(true);
    }
  }, [usedKey, autoDone]);
  const sites = Object.entries(view?.verificationSites || {});
  const ai = view?.ai;
  const manualGenius = ai?.choices?.some(item => item.source === 'Genius' && item.needsVerification);
  const siteLink = (site) => safeExternal(records.find((item) => item.source === site && item.recommended)?.sourceUrl);
  const hasText = result && !result.needsVerification && !result.descriptionFallback;
  const aiChoices = ai?.choices?.length > 0 && <div className="control-row lyrics-ai-links" aria-label="Найденные ссылки">
    {ai.choices.map((item) => <Button key={item.url} title={item.url} disabled={!!ai.opening}
      onClick={() => { setMore(false); action('lyrics-ai-open', { id: row.id, url: item.url }); }}>
      {item.needsVerification ? 'Пройти проверку в ' : 'Загрузить с '}{item.source}
    </Button>)}
  </div>;
  const sourcePicker = (records.length > 1 || records.length === 1 && !result) &&
    <select className="lyrics-source-picker" aria-label="Источник текста" value={result?.key || ''} onChange={(event) => {
      const key = event.target.value;
      setSelection(key);
      action('lyrics-select', { id: row.id, key });
    }}>
      <option value="" disabled>Выбери источник текста</option>
      {records.map((item) => <option key={item.key} value={item.key}>{[item.source, item.artistName, item.trackName,
        item.albumName, item.duration ? clock(item.duration) : ''].filter(Boolean).join(' · ')}</option>)}
    </select>;
  const siteStatus = view?.siteSearch && 'Ищем страницу ' + view.siteSearch + '…';
  const aiStatus = ai?.opening ? 'Загружаем текст по найденной ссылке…' : ai?.loading ?
    (ai.model === 'Codex' ? 'Ищем текст в интернете · Codex и подключённые сервисы…' : ai.model || 'Проверяем ссылки…') : ai?.error;
  const lookupStatus = siteStatus || aiStatus || (view?.loading && hasText ? 'Ищем в остальных источниках…' : '');
  return <Modal overlay={toast} title="Текст песни" onClose={() => onClose(reading())} wide modeless className="lyrics-dialog">
    <div className="lyrics-heading"><Artwork row={row} /><div className="lyrics-identity">
      <strong title={trackName(row)}>{trackName(row)}</strong><p title={row.artist || row.viewer}>{row.artist || row.viewer}</p>
    </div>
      <Button className="auto-lyrics" kind={autoBusy ? 'secondary' : 'primary'}
        icon={autoBusy ? Square : Sparkles} disabled={!view || (!!job?.busy && !autoBusy) || editing}
        title={autoBusy ? 'Остановить Auto' :
          'Сначала Genius и ReRuRa. Если текста нет, Codex проверит описание, поищет в сети и прослушает запись · Medium.'}
        onClick={() => {
          if (autoBusy) {
            action('lyrics-transcribe-stop', { id: row.id });
            setTranscript(false);
          } else {
            setSelection(null);
            setRefine(false);
            setMore(false);
            setTranscript(true);
            action('lyrics-auto', { id: row.id });
          }
        }}>{autoBusy ? 'Стоп' : 'Auto'}</Button>
      <Button className="transcript-tab" kind={transcript && !autoBusy ? 'primary' : 'secondary'}
        icon={job?.busy && job.id === row.id ? LoaderCircle : view?.transcript ? CircleCheck : AudioLines}
        aria-pressed={!!transcript} onClick={() => setTranscript(!transcript)}>ИИ-текст</Button>
    </div>
    <div className="lyrics-actions" role="group" aria-label="Действия с текстом">
      {transcript ? <Button className="transcript-back" icon={BookOpen} onClick={() => setTranscript(false)}>К источникам</Button> : <>
      <Button icon={RotateCcw} aria-label="Уточнить поиск" aria-expanded={refine} title="Уточнить поиск"
        onClick={() => { setRefine(!refine); setMore(false); }}><span>Уточнить</span></Button>
      <Button icon={ai?.loading ? LoaderCircle : Sparkles} kind="secondary" disabled={ai?.loading || !!ai?.opening}
        aria-label="ИИ-поиск" title="ИИ-поиск"
        onClick={() => { setMore(false); action('lyrics-ai', lookup); }}>
        <span>{ai?.loading ? 'ИИ ищет…' : 'ИИ-поиск'}</span>
      </Button>
      <IconButton icon={FileText} label={editing ? 'Показать результат' : 'Вставить свой текст'}
        aria-pressed={editing} onClick={() => { setEditing(!editing); setMore(false); }} />
      <IconButton icon={Ellipsis} label="Другие действия" aria-expanded={more}
        aria-controls="lyrics-extra" onClick={() => { setMore(!more); setRefine(false); }} />
      </>}
      <div className="lyrics-size" role="group" aria-label="Размер текста">
        <Button aria-label="Уменьшить текст" title="Уменьшить текст" disabled={fontSize <= 12} onClick={() => setFontSize(fontSize - 1)}>А−</Button>
        <Button aria-label="Увеличить текст" title="Увеличить текст" disabled={fontSize >= 24} onClick={() => setFontSize(fontSize + 1)}>А+</Button>
      </div>
    </div>
    {!!sites.length && !transcript && !hasText && !editing && !manualGenius && !autoBusy && <div className="lyrics-verification">
      <p role="status">Открой сайт и пройди проверку, если она появится. Выбери песню или закрой окно для повторного поиска.</p>
      <div className="control-row">{sites.map(([site, url]) =>
        <Button key={site} kind="secondary" onClick={() => { setTranscript(false); action('lyrics-verify',
          { ...lookup, source: site, url, exact: true, needsVerification: true }); }}>Пройти проверку в {site}</Button>)}</div>
    </div>}
    {transcript && (autoDone || background) && job.error && sites.length > 0 && <Button kind="secondary" onClick={() => setTranscript(false)}>Открыть доступные варианты проверки</Button>}
    {transcript ? <Transcript row={row} action={action} ready={!!view} result={view?.transcript}
      job={job} position={position} fontSize={fontSize} /> : <>
    {refine && <form className="lyrics-search" onSubmit={(event) => { event.preventDefault(); action('lyrics-search', lookup); }}>
      <label className="control-field"><span>Исполнитель</span><input value={artist} onChange={(event) => setArtist(event.target.value)} /></label>
      <label className="control-field"><span>Название</span><input required value={title} onChange={(event) => setTitle(event.target.value)} /></label>
      <Button type="submit" kind="secondary" icon={view?.loading ? LoaderCircle : RotateCcw} disabled={view?.loading || !title.trim()}>
        {view?.loading ? 'Поиск…' : 'Найти текст'}
      </Button>
    </form>}
    {more && <div className="lyrics-extra" id="lyrics-extra">
      <div className="control-row">
        {['Genius', 'ReRuRa'].map((site) => <Button key={site} icon={ExternalLink} kind="subtle"
          disabled={view?.siteSearch === site} onClick={() => { setMore(false); action('lyrics-verify', {
            ...lookup, source: site, url: result?.source === site ? source : siteLink(site),
          }); }}>Открыть в {site}</Button>)}
        {row.source === 'SoundCloud' && <Button icon={FileText} kind="subtle"
          onClick={() => { setMore(false); action('description', { id: row.id }); }}>Описание SoundCloud</Button>}
      </div>
      {hasText && !manualGenius && aiChoices}
      {ai?.notice && <p className="control-text">{ai.notice}</p>}
    </div>}
    {lookupStatus && <p className="control-text lyrics-status" role="status" title={lookupStatus}>{lookupStatus}</p>}
    {manualGenius && !hasText && <p className="control-text" role="status">
      Автоматически проверить страницу не удалось. Если Genius покажет капчу, пройди её в отдельном окне.
    </p>}
    {!hasText && aiChoices}
    {ai?.error && !ai.loading && !manualGenius && <div className="control-row">
      <Button disabled={!!view?.siteSearch} onClick={() => action('lyrics-verify', { ...lookup, source: 'Genius' })}>
        Открыть в Genius
      </Button>
    </div>}
    {autoBusy && <p role="status" className="control-text lyrics-status">{job.message}</p>}
    {editing ? <form className="control-stack" onSubmit={(event) => {
      event.preventDefault();
      action('lyrics-save', { id: row.id, text: manual });
      setEdited(false);
      setEditing(false);
    }}>
      <label className="control-field"><span>Свой текст</span><textarea rows={10} maxLength={100000} value={manual}
        onChange={(event) => { setManual(event.target.value); setEdited(true); }} /></label>
      <div className="control-row"><Button type="submit" kind="primary">Сохранить текст</Button>
        {view?.manual && <Button onClick={() => {
          action('lyrics-save', { id: row.id, text: '' }); setManual(''); setEdited(false); setEditing(false);
        }}>Удалить свой текст</Button>}</div>
    </form> : <>
      {view?.error && result && <p role="status" className="control-text lyrics-status" title={view.error}>{view.error}</p>}
      {result ? <div className="lyrics-result"><div className="lyrics-source">
        {sourcePicker || (!source && <span>{result.source}</span>)}
        {source && <a href={source} target="_blank" rel="noreferrer" title={'Открыть оригинал в ' + result.source}
          aria-label={'Открыть оригинал в ' + result.source}>{!sourcePicker && result.source} <ExternalLink size={13} /></a>}
        {result.cachedCopy && <span className="lyrics-saved" title="Сохранённая копия">Сохранено</span>}
      </div>
        {result.descriptionFallback && <p className="control-text lyrics-status">Полное описание SoundCloud</p>}
        {result.needsVerification ? !sites.length && <div className="control-row">
          <p className="control-text">Сайт просит подтвердить вход.</p>
          <Button onClick={() => action('lyrics-verify', { ...lookup, source: result.source, url: source })}>
            Пройти проверку в {result.source}
          </Button>
        </div> : <pre ref={lyricsText} className={isLirik ? "lirik-reader" : undefined} style={{ fontSize }} tabIndex={0} aria-label="Прокручиваемый текст песни">{result.instrumental ?
          'Запись отмечена как инструментальная.' : isLirik ? <LirikText text={result.plainLyrics || ''} /> : result.plainLyrics}</pre>}</div>
        : <>{sourcePicker}{!sites.length && !autoBusy && <Empty title={view?.loading || !view ? 'Ищем текст…' : records.length ? 'Найдены возможные совпадения' : 'Текст не найден'}
          body={view?.error || (view?.loading ? '' : 'Уточни исполнителя и название или добавь текст вручную.')} icon={BookOpen} />}
          {view?.error && !sites.length && <div className="control-row">
            {['Genius', 'ReRuRa'].map(site => <Button key={site} disabled={!!view.siteSearch}
              onClick={() => action('lyrics-verify', { ...lookup, source: site })}>Открыть в {site}</Button>)}
          </div>}</>}
    </>}
    </>}
  </Modal>;
}
