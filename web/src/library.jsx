import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, AudioLines, ChevronDown, ChevronUp, ChevronRight, CircleAlert, Crown, Disc3, GripVertical,
  ExternalLink, FileAudio, FolderOpen, History, Link, ListMusic, Play, Plus, Radio, RotateCcw, Search, Settings2, SlidersHorizontal, Trash2, Users } from 'lucide-react';
import { Artwork, Button, Controls, Empty, IconButton, Modal } from './ui';
import { backgrounds, pixelScenes, themes } from './themes';
import { clock, rating, relevantMatch, trackName } from './model';

function statusClass(row) {
  if (row.error) return 'danger';
  if (['Готово', 'Играет', 'Прослушано'].includes(row.status)) return 'success';
  if (row.status === 'Ждёт оценки') return 'accent';
  return '';
}

const autoLabels = { queued: 'Текст в очереди', searching: 'Auto · ищем текст', ready: 'Текст готов', failed: 'Текст не найден' };
const queueType = 'application/x-brediktune-track';

function insertionPoint(list, y) {
  const items = list.querySelectorAll('[data-queue-id]');
  for (const item of items) {
    const rect = item.getBoundingClientRect();
    if (y <= rect.bottom) {
      return { anchor: item.dataset.queueId, after: y >= rect.top + rect.height / 2 };
    }
  }
  return { anchor: items[items.length - 1].dataset.queueId, after: true };
}

function useQueueDrag(rows, action, enabled) {
  const [dragged, setDragged] = useState(null);
  const [marker, setMarker] = useState(null);
  const pointer = useRef(null);

  function leave() {
    pointer.current = null;
    setMarker(null);
  }
  function reset() {
    leave();
    setDragged(null);
  }
  useEffect(() => {
    if (dragged && (!enabled || !rows.some(row => row.id === dragged))) reset();
  }, [dragged, rows, enabled]);

  function highlight(list, y) {
    const point = insertionPoint(list, y);
    setMarker(prev => point.anchor === dragged ? null :
      prev?.anchor === point.anchor && prev.after === point.after ? prev : point);
  }
  useEffect(() => {
    if (!dragged) return;
    // Keep scrolling even when the pointer is stationary at the edge.
    const timer = setInterval(() => {
      if (!pointer.current) return;
      const { list, y } = pointer.current;
      const viewport = list.closest('.queue-scroll');
      if (!viewport) return;
      const rect = viewport.getBoundingClientRect();
      const top = rect.top + list.querySelector('.track-labels').offsetHeight;
      const speed = y < top + 22 ? -1 : y > rect.bottom - 22 ? 1 : 0;
      if (speed) {
        viewport.scrollTop += speed * 12;
        highlight(list, y);
      }
    }, 30);
    return () => clearInterval(timer);
  }, [dragged]);

  function over(event) {
    if (!event.dataTransfer.types.includes(queueType)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    pointer.current = { list: event.currentTarget, y: event.clientY };
    highlight(event.currentTarget, event.clientY);
  }
  const listProps = !dragged ? {} : {
    onDragEnter: over,
    onDragOver: over,
    onDragLeave(event) {
      if (!event.currentTarget.contains(event.relatedTarget)) leave();
    },
    onDrop(event) {
      if (event.dataTransfer.getData(queueType) !== dragged) return;
      event.preventDefault();
      const point = insertionPoint(event.currentTarget, event.clientY);
      if (dragged !== point.anchor) action('move', { id: dragged, ...point });
      reset();
    },
    onDragEnd: reset,
  };
  function rowProps(id) {
    if (!enabled) return {};
    return {
      draggable: true,
      'data-queue-id': id,
      'data-dragging': dragged === id || undefined,
      'data-insert': marker?.anchor === id ? (marker.after ? 'after' : 'before') : undefined,
      onDragStart(event) {
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.setData(queueType, id);
        setDragged(id);
      },
    };
  }
  return { listProps, rowProps };
}

export function TrackList({ rows, state, action, onSelect, history = false, empty, compact = false }) {
  const { listProps, rowProps } = useQueueDrag(rows, action, !history && rows.length > 1);
  if (!rows.length) return empty || <Empty title="Записей нет" icon={ListMusic} />;
  return <div {...listProps} className={'track-list ' + (compact ? 'compact' : '')}>
    <div className="track-columns track-labels" aria-hidden="true"><span>Запись</span><span>{history ? 'Оценка' : 'Статус'}</span><span>Время</span><span /></div>
    <ul>
      {rows.map((row, index) => {
        const playing = state.now?.id === row.id || state.currentId === row.id;
        const paused = playing && row.status === 'Играет' && !state.player.playing;
        const selected = state.selected?.id === row.id;
        const donation = row.donation_priority ? [
          { donationalerts: 'DonationAlerts', donatex: 'DonateX' }[row.donation_provider],
          row.donation_amount, row.donation_currency,
        ].filter(Boolean).join(' ') : '';
        const metadata = [row.artist, row.viewer, donation, row.source].filter(Boolean).join(' · ');
        const textState = state.autoLyrics?.[row.id];
        return <li key={row.id} {...rowProps(row.id)}
          className={'track-columns track-row ' + (selected ? 'selected ' : '') + (playing ? 'current' : '')}>
          <div className="track-entry">
            {!history && rows.length > 1 && <div className="track-order">
              <span className="track-grip" title="Перетащи трек на новое место"><GripVertical size={18} /></span>
              <div>
                <IconButton icon={ChevronUp} label={'Поднять ' + trackName(row)} disabled={index === 0}
                  onClick={() => action('move', { id: row.id, delta: -1 })} />
                <IconButton icon={ChevronDown} label={'Опустить ' + trackName(row)} disabled={index === rows.length - 1}
                  onClick={() => action('move', { id: row.id, delta: 1 })} />
              </div>
            </div>}
            <Artwork row={row} />
            <button type="button" className="track-select" aria-pressed={selected} onClick={() => onSelect(row)}
              onDoubleClick={() => row.playable && action('play', { id: row.id })}>
              <span className="track-title"><strong title={row.title}>{trackName(row)}</strong>
                <span title={metadata}>{metadata}</span></span>
              {(row.vip_priority || row.reward_priority || row.donation_priority) ? <Crown size={15}
                aria-label={row.donation_priority ? 'Донатный заказ' : 'Приоритетная заявка'} className="priority-icon" /> : null}
            </button>
          </div>
          <div className="track-state">
            <span className={'chip track-status ' + (paused && !history ? 'accent' : statusClass(row))}>
              {history ? rating(row) || row.status : paused ? 'На паузе' : row.status}
            </span>
            {!history && autoLabels[textState] && <small className={'auto-state ' + textState}>
              {autoLabels[textState]}</small>}
            {!history && row.heardBefore && <span className="heard-badge">Уже прослушано</span>}
          </div>
          <span className="track-time">{row.duration > 0 ? clock(row.duration) : '—'}</span>
          <div className="track-row-actions">
            <IconButton icon={playing && state.player.playing ? AudioLines : Play}
              label={'Воспроизвести ' + trackName(row)} disabled={!row.playable}
              onClick={() => action('play', { id: row.id })} />
            <IconButton icon={Trash2} className="track-delete" label={'Удалить ' + trackName(row)}
              onClick={() => action('delete', { id: row.id })} />
          </div>
        </li>;
      })}
    </ul>
  </div>;
}

function YandexHelp({ row, state, action, goSettings }) {
  const currentMode = state.yandex?.mode || '';
  const [mode, setMode] = useState(currentMode);
  const checking = state.yandex?.checking === row.id;
  return <div className="yandex-help">
    <div className="control-row">
      {row.sourceUrl && <a className="button secondary" href={row.sourceUrl} target="_blank" rel="noreferrer">
        <ExternalLink size={16} aria-hidden="true" /> Открыть в Яндексе
      </a>}
      <Button kind="subtle" onClick={() => goSettings('yandex')}>Настройки сессии</Button>
    </div>
    <div className="yandex-auth-row">
      <label className="control-field"><span>Источник входа Яндекса</span>
        <select value={mode} onChange={(event) => setMode(event.target.value)} disabled={checking}>
          <option value="">Выбрать источник</option>
          {Object.entries(state.yandex?.sources || {}).map(([key, title]) =>
            <option key={key} value={key}>{title}</option>)}
        </select>
      </label>
      <Button icon={RotateCcw} kind="secondary" disabled={!mode || checking}
        onClick={() => action('yandex-retry', { id: row.id, mode })}>
        {checking ? 'Проверяю вход…' : 'Проверить и повторить'}
      </Button>
    </div>
  </div>;
}

export function RowActions({ row, state, action, history = false, goSettings, goAlbums, showFinish = true }) {
  if (!row) return null;
  const invoke = (name, data) => action(name, { id: row.id, ...data });
  return <div className="row-actions">
    {history && <div className="row-action-top">
      <div><strong>{trackName(row)}</strong><span>{row.reward_title || (row.donation_priority ? [row.donation_amount, row.donation_currency].join(' ') : row.viewer)}</span></div>
    </div>}
    {row.error && <div className="source-error" role="status"><CircleAlert size={17} /><div>{row.error}
      {row.source === 'VK' && <Button className="link-button" onClick={goSettings}>Настроить VK Музыку</Button>}
    </div></div>}
    {row.error && row.source === 'Яндекс Музыка' && !row.replacement &&
      <YandexHelp key={row.id + ':' + (state.yandex?.mode || '')} row={row} state={state} action={action} goSettings={goSettings} />}
    <div className="control-row">
      {history ? <Button icon={RotateCcw} onClick={() => invoke('restore')}>Вернуть в очередь</Button> : <>
        <Button icon={Search} disabled={['Загрузка', 'Играет'].includes(row.status)}
          onClick={() => row.source === 'Альбом' ? goAlbums(row.album_id) : invoke('find')}>Найти версию</Button>
        <Button icon={RotateCcw} onClick={() => invoke('retry')} disabled={!(row.error || ['Нужна замена', 'Ошибка'].includes(row.status))}>
          Повторить
        </Button>
        {showFinish && <Button onClick={() => invoke('finish')}>Завершить</Button>}
      </>}
      <Button icon={Trash2} kind="danger-text" onClick={() => invoke('delete')}>Удалить</Button>
    </div>
  </div>;
}

export function Queue({ state, action, onSelect, goSettings, goAlbums, upload, busy, viewer, setViewer, canReview, showReview,
  toggleReview }) {
  const [url, setUrl] = useState('');
  const [requestFormOpen, setRequestFormOpen] = useState(false);
  const [openRewards, setOpenRewards] = useState(false);
  const [openActions, setOpenActions] = useState(null);
  const fileInput = useRef(null);
  const { twitch, queue, selected } = state;
  const ready = queue.filter((row) => row.status === 'Готово').length;
  const pending = queue.filter((row) => row.status === 'Ждёт оценки').length;
  const selectedRequest = queue.find((row) => row.id === selected?.id);
  const canFinish = selectedRequest && !['Прослушано', 'Пропущено'].includes(selectedRequest.status);
  const actionsOpen = openActions?.id === selectedRequest?.id ? openActions?.open : !!selectedRequest?.error;
  return <section className="panel queue-panel" aria-label="Очередь">
    <div className="queue-header">
      <div className="queue-title"><h1>Очередь</h1>
        <span className="count" aria-label={'Заявок: ' + queue.length}>{queue.length}</span>
        <div className="queue-metrics">
          <span><i className="signal" aria-hidden="true" /><b>{ready}</b> готово</span>
          <span><b>{pending}</b> ждут оценки</span>{busy && <span role="status">Импорт MP3…</span>}
        </div>
        <div className="queue-tools">
          {canReview && !showReview && <Button icon={SlidersHorizontal} kind="subtle" onClick={toggleReview}>
            Оценка
          </Button>}
          <IconButton icon={Plus} className="compact-request-toggle" label="Добавить заявку"
            aria-expanded={requestFormOpen} aria-controls="queue-request-form"
            onClick={() => setRequestFormOpen((value) => !value)} />
          <Button icon={Settings2} className="reward-toggle" aria-label="Награды Twitch" title="Награды Twitch"
            aria-expanded={openRewards} onClick={() => setOpenRewards(!openRewards)}><span>Награды Twitch</span></Button>
        </div>
      </div>
    <form id="queue-request-form" className={'request-form' + (requestFormOpen ? ' request-form-open' : '')} onSubmit={async (event) => {
      event.preventDefault();
      if (url.trim() && await action('add', { url: url.trim(), viewer })) {
        setUrl('');
        setRequestFormOpen(false);
      }
    }}>
      <label className="with-icon"><Link size={17} /><input aria-label="Ссылка на трек" placeholder="Ссылка на трек или альбом"
        value={url} onChange={(event) => setUrl(event.target.value)} required maxLength={4096} /></label>
      <input className="viewer-input" aria-label="Ник зрителя" placeholder="Ник зрителя"
        value={viewer} onChange={(event) => setViewer(event.target.value)} maxLength={100} />
      <Button type="submit" kind="primary" icon={Plus} disabled={!url.trim()}>Добавить</Button>
      <IconButton icon={FileAudio} label="Импорт MP3" disabled={busy} onClick={() => fileInput.current?.click()} />
      <input hidden ref={fileInput} type="file" accept=".mp3,audio/mpeg" multiple aria-label="Файлы MP3"
        onChange={(event) => { upload([...event.target.files]); event.target.value = ''; }} />
    </form>
    {openRewards && <div className="reward-tools">
      <select value={twitch.rewardIndex} aria-label="Активная награда Twitch" disabled={!twitch.hasRewards}
        onChange={(event) => action('reward-select', { index: Number(event.target.value) })}>
        {twitch.rewardIndex < 0 && <option value={-1}>Выбери награду</option>}
        {twitch.rewards.map((label, index) => <option key={index} value={index}>{label}</option>)}
      </select>
      <Button disabled={!twitch.canConfigure} onClick={() => action('rewards')}>Настроить</Button>
      <IconButton icon={RotateCcw} label="Обновить награды" disabled={!twitch.canRefresh} onClick={() => action('reward-refresh')} />
      <Button onClick={() => action('reward-create')}>Создать награду</Button>
    </div>}
    </div>
    <div className="queue-scroll" tabIndex={0} aria-label="Список заявок">
      <TrackList rows={queue} state={state} action={action} onSelect={onSelect}
        empty={<div className="queue-empty"><div className="queue-prompt">
          <h2>Очередь пока пуста</h2>
          <p>Перетащи сюда файлы MP3, вставь ссылку выше или подключи заказы зрителей.</p>
          <div className="control-row">
            <Button icon={FileAudio} disabled={busy} onClick={() => fileInput.current?.click()}>Загрузить MP3</Button>
            <Button icon={Crown} onClick={() => goSettings('donations')}>Настроить донаты</Button>
          </div>
        </div></div>} />
    </div>
    {selectedRequest && <div className="queue-footer">
      <div className="queue-selected">
        <strong title={trackName(selectedRequest)}>{trackName(selectedRequest)}</strong>
        {canFinish && <Button onClick={() => action('finish', { id: selectedRequest.id })}>Завершить</Button>}
        <IconButton icon={SlidersHorizontal} label="Действия с заявкой"
          aria-expanded={actionsOpen} onClick={() => setOpenActions({ id: selectedRequest.id, open: !actionsOpen })} />
      </div>
      {actionsOpen &&
        <RowActions row={selectedRequest} action={action} state={state} goSettings={goSettings}
          goAlbums={goAlbums} showFinish={false} />}
    </div>}
  </section>;
}

export function HistoryPage({ state, action, onSelect, goSettings, goAlbums }) {
  const [query, setQuery] = useState('');
  const [order, setOrder] = useState('recent');
  const [limit, setLimit] = useState(80);
  const rows = useMemo(() => {
    const filtered = state.history.filter((row) => relevantMatch(row, query));
    if (order === 'top') {
      const score = (row) => row.rating_scale && (row.rating_scale !== 10 || row.review) ? row.rating * 66 / row.rating_scale : 11 + (row.rating - 1) * 55 / 9;
      return filtered.filter((row) => row.rating !== null && row.source !== 'Альбом')
        .sort((a, b) => score(b) - score(a));
    }
    return filtered;
  }, [state.history, query, order]);
  return <section className="panel library-page">
    <div className="section-heading"><div><h1>История</h1><p>Прослушанные записи и сохранённые оценки</p></div>
      <span className="count">{state.history.length}</span></div>
    <div className="filter-row">
      <label className="with-icon"><Search size={17} /><input aria-label="Поиск в истории" placeholder="Поиск по названию"
        value={query} onChange={(event) => { setQuery(event.target.value); setLimit(80); }} /></label>
      <select aria-label="Порядок треков в истории" value={order} onChange={(event) => { setOrder(event.target.value); setLimit(80); }}>
        <option value="recent">Сначала новые</option><option value="top">Топ треков</option>
      </select>
    </div>
    <TrackList rows={rows.slice(0, limit)} state={state} action={action} onSelect={onSelect} history
      empty={<Empty title={query ? 'Ничего не найдено' : 'История пуста'} icon={History} />} />
    {rows.length > limit && <Button className="load-more" onClick={() => setLimit(limit + 80)}>Показать ещё</Button>}
    <RowActions row={state.history.some((row) => row.id === state.selected?.id) ? state.selected : null}
      action={action} state={state} history goSettings={goSettings} goAlbums={goAlbums} />
  </section>;
}

export function Profiles({ state, action, onSelect }) {
  const [key, setKey] = useState(null);
  const [nickname, setNickname] = useState('');
  const [query, setQuery] = useState('');
  const viewer = state.profiles.find((row) => row.viewer_key === key);
  const profileRows = query.trim() ? state.profiles.filter((row) =>
    row.nickname.toLocaleLowerCase('ru').includes(query.trim().toLocaleLowerCase('ru'))) : state.profiles;
  return <section className="panel library-page">
    <div className="section-heading"><div><h1>Зрители</h1><p>Заявки, оценки и приоритет VIP</p></div><span className="count">{state.profiles.length}</span></div>
    <div className="filter-row">
      <label className="with-icon"><Search size={17} /><input aria-label="Найти зрителя" placeholder="Найти зрителя"
        value={query} onChange={(event) => setQuery(event.target.value)} /></label>
      <form className="inline-form" onSubmit={(event) => {
        event.preventDefault();
        action('vip', { mode: 'nickname', nickname });
        setNickname('');
      }}>
        <input required placeholder="Ник в Twitch" aria-label="Ник для VIP" value={nickname} onChange={(event) => setNickname(event.target.value)} />
        <Button type="submit" icon={Crown} disabled={!nickname.trim()}>Выдать VIP</Button>
      </form>
    </div>
    {profileRows.length ? <ul className="viewer-list">
      {profileRows.map((row) => <li key={row.viewer_key}><button type="button" aria-pressed={key === row.viewer_key}
        onClick={() => { setKey(row.viewer_key); action('profile', { id: row.viewer_key }); }}>
        <span className="avatar">{row.nickname.slice(0, 2).toUpperCase()}</span>
        <span><strong>{row.nickname}</strong><small>{row.total} заявок · {row.rated} оценено</small></span>
        <span className="viewer-value">{row.vip ? <Crown size={15} /> : null}{row.average66 == null ? '—' :
          (row.average66 * (state.preferences.maximum || 66) / 66).toLocaleString('ru', { maximumFractionDigits: 1 }) + ' / ' + (state.preferences.maximum || 66)} <ChevronRight size={15} /></span>
      </button></li>)}
    </ul> : <Empty title="Зрители не найдены" icon={Users} />}
    {viewer && <div className="profile-details">
      <div className="panel-bar"><h2>{viewer.nickname}</h2>{viewer.vip ? <span className="chip accent">VIP · {Math.max(0, 3 - viewer.vip_used)}/3</span> : null}</div>
      <div className="control-row">{viewer.vip ? <>
        <Button onClick={() => action('vip', { id: key, mode: 'reset' })}>Обновить лимит VIP</Button>
        <Button kind="danger-text" onClick={() => action('vip', { id: key, mode: 'remove' })}>Снять VIP</Button>
      </> : <Button icon={Crown} onClick={() => action('vip', { id: key, mode: 'grant' })}>Выдать VIP</Button>}</div>
      <TrackList rows={state.profileTracks} state={state} action={action} onSelect={onSelect} history compact />
    </div>}
  </section>;
}

export function Albums({ state, action }) {
  const [url, setUrl] = useState('');
  const album = state.album;
  return <section className="panel library-page">
    <div className="section-heading"><div><h1>Альбомы</h1><p>Одна заявка и одна оценка для всего альбома</p></div>
      <span className="count">{state.albums.length}</span></div>
    <form className="album-form" onSubmit={(event) => {
      event.preventDefault();
      action('album-import', { url });
      setUrl('');
    }}>
      <label className="with-icon"><Link size={17} /><input required value={url} onChange={(event) => setUrl(event.target.value)}
        aria-label="Ссылка на альбом" placeholder="Ссылка на альбом или плейлист" /></label>
      <Button type="submit" kind="primary" icon={Plus} disabled={!url.trim()}>Скачать альбом</Button>
    </form>
    {album ? <div className="album-details">
      <Button icon={ArrowLeft} onClick={() => action('album-back')}>Все альбомы</Button>
      <div className="album-heading"><Artwork row={album.request} /><div><h2>{trackName(album.request)}</h2>
        <p>от {album.request.viewer} · {album.request.status}</p></div></div>
      <div className="control-row">
        <Button kind="primary" icon={Play} onClick={() => action('album-play', { id: album.id, index: 0 })}>Слушать</Button>
        <Button icon={RotateCcw} onClick={() => action('album-retry', { id: album.id })}>Повторить загрузки</Button>
        <Button icon={FolderOpen} onClick={() => action('album-folder', { id: album.id })}>Папка</Button>
        <Button icon={Trash2} kind="danger-text" onClick={() => action('album-delete', { id: album.id })}>Удалить альбом</Button></div>
      <ul className="album-tracks">{album.tracks.map((row, index) => <li key={row.id}>
        <div><strong>{index + 1}. {trackName(row)}</strong><small>{clock(row.duration)} · {row.status}{autoLabels[state.autoLyrics?.[row.id]] && ' · ' + autoLabels[state.autoLyrics[row.id]]}{row.error && ' · ' + row.error}</small></div>
        <IconButton icon={Play} label={'Начать с ' + trackName(row)} disabled={!row.playable}
          onClick={() => action('album-play', { id: album.id, index })} />
      </li>)}</ul>
    </div> : state.albums.length ? <ul className="viewer-list album-list">{state.albums.map((albumItem) =>
      <li key={albumItem.id} className="track-entry">
        <Artwork row={albumItem.artwork} />
        <button type="button" className="track-select" onClick={() => action('album-open', { id: albumItem.id })}>
          <span className="track-title"><strong>{albumItem.title}</strong>
            <small>{[albumItem.artist, albumItem.year, albumItem.source].filter(Boolean).join(' · ')}</small></span>
          <span className="viewer-value">{albumItem.downloaded || 0}/{albumItem.tracks}<ChevronRight size={16} /></span>
        </button>
      </li>)}</ul> : <Empty title="Альбомов пока нет" body="Вставь ссылку на альбом или плейлист." icon={Disc3} />}
  </section>;
}

function LyricsKey({ name, configured, save }) {
  const [key, setKey] = useState('');
  return <form className="control-stack" onSubmit={async (event) => {
    event.preventDefault();
    if (await save({ key })) setKey('');
  }}>
    <label className="control-field"><span>Ключ {name}</span>
      <input type="password" value={key} autoComplete="off" spellCheck={false} maxLength={256}
        placeholder={configured ? 'Ключ сохранён в Windows' : 'Вставь ключ ' + name}
        onChange={(event) => setKey(event.target.value)} />
    </label>
    <div className="control-row">
      <Button type="submit" disabled={!key.trim()}>Сохранить ключ</Button>
      {configured && <Button kind="danger-text" onClick={() => save({ remove: true })}>Удалить ключ</Button>}
    </div>
  </form>;
}


const steps = [
  { id: 'twitch', name: 'Twitch', title: 'Подключи свой канал' },
  { id: 'donations', name: 'Донаты', title: 'Принимай заявки из донатов' },
  { id: 'extension', name: 'Чат и награды', title: 'Открой чат и выбери награду' },
  { id: 'vk', name: 'VK Музыка', title: 'Войди в VK Музыку' },
  { id: 'yandex', name: 'Яндекс Музыка', title: 'Войди в Яндекс Музыку' },
  { id: 'lyrics', name: 'Тексты и API', title: 'Настрой поиск текстов' },
  { id: 'appearance', name: 'Оформление', title: 'Выбери фон и цвета' },
  { id: 'rating', name: 'Оценка и звук', title: 'Задай шкалу оценки' },
];

function CopyValue({ value }) {
  const [label, setLabel] = useState('Копировать');
  useEffect(() => { setLabel('Копировать'); }, [value]);
  return <div className="control-row"><code>{value}</code>
    <Button onClick={async () => {
      try { await navigator.clipboard.writeText(value); setLabel('Скопировано'); }
      catch { setLabel('Выдели адрес и нажми Ctrl+C'); }
    }}>{label}</Button></div>;
}

function Scale({ value, change }) {
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);
  return <><form className="control-row scale" onSubmit={e => { e.preventDefault(); change({ maximum: Number(draft) }); }}>
    <label>Максимум баллов <input type="number" min="1" max="10000" step="1" required value={draft}
      onChange={e => setDraft(e.target.value)} /></label>
    {[67, 69, 100].map(n => <Button key={n} aria-pressed={value === n} onClick={() => {
      setDraft(String(n)); change({ maximum: n });
    }}>{n}</Button>)}
    <Button type="submit" disabled={Number(draft) === value}>Применить</Button>
  </form><p className="control-text">Можно задать целое число от 1 до 10 000. Предыдущие оценки останутся на своих шкалах. В рейтинге сравниваются доли от максимума.</p></>;
}

function TwitchSetup({ twitch, action, link }) {
  const [clientId, setId] = useState('');
  return <>
    <ol className="instructions">
      <li>Войди в консоль под аккаунтом стримера. Для регистрации нужна двухфакторная аутентификация.</li>
      <li>Нажми Register Your Application. Придумай уникальное имя, выбери категорию и тип Public. В OAuth Redirect URLs добавь адрес ниже и нажми Add.</li>
      <li>Нажми Create → Manage. Скопируй Client ID и вставь его сюда. Client Secret не нужен.</li>
    </ol>
    <div className="setup-links">{link('twitch', 'Получить Client ID')}<CopyValue value="http://localhost" /></div>
    <form className="control-row" onSubmit={e => {
      e.preventDefault();
      if (clientId.trim()) action('setup-id', { clientId });
      else action('connect');
    }}>
      <input aria-label="Client ID Twitch" placeholder={twitch.hasId ? 'Client ID сохранён' : 'Вставь Client ID Twitch'}
        value={clientId} autoComplete="off" onChange={e => setId(e.target.value)} />
      <Button type="submit" icon={Radio} kind="primary" disabled={twitch.connecting || (!clientId.trim() && !twitch.hasId)}>
        {twitch.connecting ? 'Ожидаем вход' : twitch.hasId ? 'Переподключить Twitch' : 'Войти в Twitch'}</Button>
    </form>
    <p role="status">{twitch.status}</p>
    {twitch.code && !twitch.login && <div className="setup-note">Введи код только на странице Twitch и подтверди вход.
      <CopyValue value={twitch.code} />{link('activate', 'Открыть ввод кода')}</div>}
    {twitch.login && <Button onClick={() => action('reward-create')}>Создать награду без расширения</Button>}
  </>;
}

export function Settings({ state, action, control, musicService, setMusicService, section, setSection }) {
  const { preferences, twitch } = state;
  const modern = preferences.maximum != null;
  const [step, setStep] = useState(null);
  const wizard = step !== null;
  const anchor = useRef(null);
  const jump = id => document.getElementById('settings-' + id)?.scrollIntoView({ block: 'start' });
  useEffect(() => {
    if (!section || !state.settings) return;
    if (section === 'twitch') go(0);
    else if (!wizard) jump(section);
    setSection('');
  }, [section, Boolean(state.settings), wizard]);
  useEffect(() => { anchor.current?.scrollIntoView({ block: 'start' }); }, [step]);
  const change = patch => action('prefs', patch);
  const go = n => {
    const next = n >= steps.length ? null : n;
    setStep(next);
    change({ setupStep: next ?? 0 });
  };
  const link = (page, label) => <Button icon={ExternalLink} onClick={() => action('setup-link', { page })}>{label}</Button>;
  const browser = <label className="control-field"><span>Браузер для входа и ссылок</span>
    <select value={preferences.browser} onChange={e => change({ browser: e.target.value })}>
      <option value="default">По умолчанию в Windows</option>
      <option value="chrome">Chrome</option><option value="edge">Edge</option>
      <option value="yandex">Яндекс Браузер</option><option value="opera">Opera</option>
      <option value="firefox">Firefox</option>
    </select></label>;
  const player = <section className="setting-group"><h3>Плеер и результаты</h3>
      <label className="check-row">
        <input type="checkbox" checked={preferences.normalization}
          onChange={(event) => change({ normalization: event.target.checked })} />
        <span>Выравнивание громкости и лимитер</span>
      </label>
      <p className="control-text">Плеер измеряет громкость при первом открытии записи. Тихие записи сохраняют исходный уровень или усиливаются, если пики позволяют.</p>
      <label className="check-row">
        <input type="checkbox" checked={preferences.recovery}
          onChange={(event) => change({ recovery: event.target.checked })} />
        <span>Восстанавливать позицию и черновики оценок</span>
      </label>
      <p className="control-text">После перезапуска трек откроется на паузе, а незаконченные оценки восстановятся.</p>
      <label className="check-row">
        <input type="checkbox" checked={preferences.shareCards}
          onChange={(event) => change({ shareCards: event.target.checked })} />
        <span>Карточки результатов</span>
      </label>
      <p className="control-text">У сохранённой оценки появится кнопка для выгрузки PNG и копирования результата.</p>
    </section>;
  const rating = <section className="setting-group"><h3>Оценка</h3>{modern && <Scale value={preferences.maximum} change={change} />}<label className="check-row">
      <input type="checkbox" checked={preferences.beat} onChange={(event) => change({ beat: event.target.checked })} />Показывать «Трек / Бит»
    </label></section>;
  const appearance = <section className="setting-group"><h3>Оформление</h3>
      <div className="swatches">{Object.entries(themes).map(([id, theme]) => <button type="button" key={id}
        aria-pressed={preferences.theme === id} onClick={() => change({ theme: id })}>
        <i style={{ background: theme.accent }} />{theme.label}
      </button>)}</div>
      <div className="scene-options" aria-label="Пиксельный фон">
        {Object.entries(pixelScenes).map(([id, scene]) => <button key={id} type="button" aria-pressed={preferences.scene === id}
          onClick={() => change({ scene: id })}><i className={'scene-tile scene-' + id} aria-hidden="true" />
          <strong>{scene.label}</strong><small>{scene.description}</small></button>)}
      </div>
      <label className="control-field"><span>Движение фона</span><select value={preferences.motion}
        onChange={(event) => change({ motion: event.target.value })}>
        {Object.entries(backgrounds).map(([id, item]) => <option key={id} value={id}>{item.label}</option>)}
      </select></label>
    </section>;
  const lyrics = <section className="setting-group"><h3>Поиск текстов песен</h3>
      <label className="check-row">
        <input type="checkbox" checked={preferences.autoLyrics !== false}
          onChange={(event) => change({ autoLyrics: event.target.checked })} />
        <span>Auto · искать текст в фоне для всей очереди</span>
      </label>
      <p className="control-text">Поиск начинается после загрузки трека. До двух песен одновременно, включая треки альбомов. Готовые тексты сохраняются.</p>
      <p className="control-text">Если текст сразу не найден, Codex получает аудио для распознавания. Для поиска по словам сервисы могут получить короткую фразу. Используются лимиты Codex и подключённых сервисов.</p>
      <LyricsKey name="Google AI Studio" configured={state.gemini?.configured}
        save={(data) => action('gemini-key', data)} />
      <LyricsKey name="Tavily" configured={state.lyricsIndex?.tavily}
        save={(data) => action('lyrics-index-key', { ...data, provider: 'tavily' })} />
      <LyricsKey name="Serper" configured={state.lyricsIndex?.serper}
        save={(data) => action('lyrics-index-key', { ...data, provider: 'serper' })} />
    </section>;
  const music = <section className="setting-group"><h3>Музыкальные сервисы</h3>
      <p className="control-text">Движок VK и Яндекс Музыки {state.network?.ruRunning ? 'запущен' : 'недоступен'}.
        Для обхода VPN выбери <code>resources/TwitchTuneWeb/twitchtune_RU.exe</code>.</p>
      {!wizard && <div className="segment music-services" aria-label="Музыкальный сервис">
        <Button aria-pressed={musicService === 'vk'} onClick={() => setMusicService('vk')}>VK Музыка</Button>
        <Button aria-pressed={musicService === 'yandex'} onClick={() => setMusicService('yandex')}>Яндекс Музыка</Button>
      </div>}
      <Controls node={state.musicSettings?.[wizard ? steps[step].id : musicService]} control={control} />
    </section>;
  const donations = <Controls node={state.donationSettings} control={control} />;
  const extension = <Controls node={state.extensionSettings} control={control} />;
  if (wizard) {
    const { id, title } = steps[step];
    const last = step === steps.length - 1;
    return <section className="panel library-page settings-page setup-wizard" ref={anchor}>
      <div className="section-heading"><h1>Настроить приложение</h1>
        <Button onClick={() => setStep(null)}>Закрыть и продолжить позже</Button></div>
      <div className="setup-progress"><span style={{ width: ((step + 1) / steps.length * 100) + '%' }} /></div>
      <div className="setup-grid">
        <div className="step-index">{steps.map((item, i) => <button type="button" key={item.id}
          aria-current={i === step ? 'step' : undefined} onClick={() => go(i)}>{item.name}</button>)}
          {browser}
          <small>Если браузер не найден, откроется системный.</small>
        </div>
        <div className="step-body" key={id}>
          <div className="setup-eyebrow">Шаг {step + 1} из {steps.length}</div>
          <h2 className="setup-title">{title}</h2>
          {id === 'twitch' && <TwitchSetup twitch={twitch} action={action} link={link} />}
          {id === 'donations' && <>
            <p>Выбери один сервис или подключи оба. Задай цену за трек в рублях. Попроси зрителя вставить ссылку в сообщение доната.</p>
            <div className="setup-note"><b>DonationAlerts</b>Зарегистрируй приложение. Вставь Redirect URI, скопируй числовой Client ID в поле ниже и нажми «Войти в DonationAlerts».
              <CopyValue value="http://127.0.0.1:8765/callback" />{link('da', 'Приложения DonationAlerts')}</div>
            <div className="setup-note"><b>DonateX</b>В настройках открой «API и доступ». Вставь External token в поле DonateX и нажми «Подключить DonateX».
              <div className="setup-links">{link('dx', 'Кабинет DonateX')}{link('dx-help', 'Где взять токен')}</div></div>
            {donations}</>}
          {id === 'extension' && <>
            <div className="control-row">{twitch.login ? link('chat', 'Открыть чат канала') : <Button onClick={() => go(0)}>Сначала войди в Twitch</Button>}</div>
            <p>Для заказов за баллы создай награду здесь. Введи название, стоимость и лимит трека. После выдачи разрешений повтори создание, если Twitch попросит. Подтверждение работает без расширения.</p>
            <div className="control-row"><Button disabled={!twitch.login} onClick={() => action('reward-create')}>Создать награду</Button>
              <Button disabled={!twitch.canConfigure} onClick={() => action('rewards')}>Выбрать награды</Button></div>
            <details><summary>Уже есть награда с сайта Twitch? Настроить расширение</summary>
              <ol className="instructions"><li>Выбери Chrome или Edge ниже и нажми «Подготовить расширение».</li>
                <li>На вкладке расширений включи режим разработчика и выбери «Загрузить распакованное расширение».</li>
                <li>Если вкладка не открылась, введи адрес ниже вручную. Программа уже скопировала путь. Нажми Ctrl+V в окне выбора папки и подтверди.</li>
                <li>Включи подтверждение через расширение и оставь открытую вкладку очереди. Для Opera и Яндекс Браузера используй награду из приложения.</li></ol>
              <div className="setup-links"><CopyValue value="chrome://extensions" /><CopyValue value="edge://extensions" /></div>
              {extension}</details></>}
          {(id === 'vk' || id === 'yandex') && <>
            <p>Открой сервис и войди в свой аккаунт. Выбери тот же браузер в источнике входа ниже и нажми «Проверить вход». Если браузер ограничивает доступ к профилю, можно выбрать другой источник или вернуться позже.</p>
            {link(id, 'Открыть ' + steps[step].name)}{music}</>}
          {id === 'lyrics' && <>
            <p>В Google AI Studio нажми Create API key и выбери проект. Для поиска страниц можно добавить Tavily или Serper. Скопируй ключ из личного кабинета, вставь в соответствующее поле и сохрани. Ключи можно пропустить.</p>
            <div className="setup-links">{link('gemini', 'Ключ Gemini')}{link('tavily', 'Ключ Tavily')}{link('serper', 'Ключ Serper')}</div>
            {lyrics}</>}
          {id === 'appearance' && appearance}
          {id === 'rating' && <>{rating}{player}</>}
          <div className="setup-footer"><Button disabled={!step} onClick={() => go(step - 1)}>Назад</Button>
            <Button kind="subtle" onClick={() => go(step + 1)}>Пропустить шаг</Button>
            <Button kind="primary" onClick={() => go(step + 1)}>{last ? 'Готово' : 'Дальше'}</Button></div>
        </div>
      </div>
    </section>;
  }
  return <section className="panel library-page settings-page" ref={anchor}>
    <div className="section-heading"><div><h1>Настройки</h1><p>Плеер, оформление и подключения</p></div><div className="control-row">
      {modern && <Button icon={Settings2} kind="primary" onClick={() => go(steps[preferences.setupStep] ? preferences.setupStep : 0)}>Настроить приложение</Button>}
      <Button icon={Crown} onClick={() => jump('donations')}>Донаты</Button>
      <Button icon={RotateCcw} onClick={() => jump('updates')}>Обновления</Button>
    </div></div>
    <div id="settings-updates"><Controls node={state.updates} control={control} /></div>
    {rating}{player}
    <div id="settings-donations">{donations}</div>
    <div id="settings-music">{music}</div>
    {modern && <section className="setting-group">{browser}</section>}
    {lyrics}{appearance}{extension}
    <div className="integration-settings"><Controls node={state.settings} control={control} /></div>
    <div className="settings-footer"><Button kind="danger-text" onClick={() => action('quit')}>Завершить BREDIKTUNE</Button></div>
  </section>;
}
