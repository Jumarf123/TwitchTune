import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDown, ArrowLeft, ArrowUp, AudioLines, ChevronRight, CircleAlert, Crown, Disc3,
  ExternalLink, FileAudio, FolderOpen, History, Link, ListMusic, Play, Plus, RotateCcw, Search, Settings2, SlidersHorizontal, Trash2, Users } from 'lucide-react';
import { Artwork, Button, Controls, Empty, IconButton } from './ui';
import { backgrounds, pixelScenes, themes } from './themes';
import { clock, rating, relevantMatch, trackName } from './model';

function statusClass(row) {
  if (row.error) return 'danger';
  if (['Готово', 'Играет', 'Прослушано'].includes(row.status)) return 'success';
  if (row.status === 'Ждёт оценки') return 'accent';
  return '';
}

export function TrackList({ rows, state, action, onSelect, history = false, empty, compact = false }) {
  if (!rows.length) return empty || <Empty title="Записей нет" icon={ListMusic} />;
  return <div className={'track-list ' + (compact ? 'compact' : '')}>
    <div className="track-columns track-labels" aria-hidden="true"><span>Запись</span><span>{history ? 'Оценка' : 'Статус'}</span><span>Время</span><span /></div>
    <ul>
      {rows.map((row) => {
        const playing = state.now?.id === row.id || state.currentId === row.id;
        const paused = playing && row.status === 'Играет' && !state.player.playing;
        const selected = state.selected?.id === row.id;
        const donation = row.donation_priority ? [
          { donationalerts: 'DonationAlerts', donatex: 'DonateX' }[row.donation_provider],
          row.donation_amount, row.donation_currency,
        ].filter(Boolean).join(' ') : '';
        const metadata = [row.artist, row.viewer, donation, row.source].filter(Boolean).join(' · ');
        return <li key={row.id} className={'track-columns track-row ' + (selected ? 'selected ' : '') + (playing ? 'current' : '')}>
          <div className="track-entry">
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
    <div className="row-action-top">
      <div><strong>{trackName(row)}</strong><span>{row.reward_title || (row.donation_priority ? [row.donation_amount, row.donation_currency].join(' ') : row.viewer)}</span></div>
      {!history && <div className="order-actions">
        <IconButton icon={ArrowUp} label="Поднять заявку" onClick={() => invoke('move', { delta: -1 })} />
        <IconButton icon={ArrowDown} label="Опустить заявку" onClick={() => invoke('move', { delta: 1 })} />
      </div>}
    </div>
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

export function Queue({ state, action, onSelect, goSettings, goAlbums, upload, busy, canReview, showReview,
  toggleReview }) {
  const [url, setUrl] = useState('');
  const [viewer, setViewer] = useState('');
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
        onChange={(event) => { upload([...event.target.files], viewer); event.target.value = ''; }} />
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
          <p>Вставь ссылку выше или подключи заказы зрителей через награды Twitch и донаты.</p>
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
      const score = (row) => row.rating_scale === 66 ? row.rating : 11 + (row.rating - 1) * 55 / 9;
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
          Number(row.average66).toLocaleString('ru', { maximumFractionDigits: 1 }) + ' / 66'} <ChevronRight size={15} /></span>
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
        <div><strong>{index + 1}. {trackName(row)}</strong><small>{clock(row.duration)} · {row.status}{row.error && ' · ' + row.error}</small></div>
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

export function Settings({ state, action, control, musicService, setMusicService, section, setSection }) {
  const { preferences } = state;
  useEffect(() => {
    if (!section) return;
    const heading = [...document.querySelectorAll('.integration-settings .setting-group h3')]
      .find((item) => item.textContent.toLowerCase().includes(section === 'donations' ? 'донат' : 'обновлен'));
    heading?.closest('.setting-group')?.scrollIntoView({ block: 'start' });
  }, [section]);
  const change = (patch) => action('prefs', patch);
  return <section className="panel library-page settings-page">
    <div className="section-heading"><h1>Настройки</h1><div className="control-row">
      <Button icon={Crown} onClick={() => setSection?.('donations')}>Донаты</Button>
      <Button icon={RotateCcw} onClick={() => setSection?.('updates')}>Обновления</Button>
    </div></div>
    <section className="setting-group"><h3>Плеер и результаты</h3>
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
    </section>
    <section className="setting-group"><h3>Поиск текстов песен</h3>
      <p className="control-text">Tavily и Serper находят страницы Genius и ReRuRa. Gemini помогает выбрать совпадение.</p>
      <LyricsKey name="Google AI Studio" configured={state.gemini?.configured}
        save={(data) => action('gemini-key', data)} />
      <LyricsKey name="Tavily" configured={state.lyricsIndex?.tavily}
        save={(data) => action('lyrics-index-key', { ...data, provider: 'tavily' })} />
      <LyricsKey name="Serper" configured={state.lyricsIndex?.serper}
        save={(data) => action('lyrics-index-key', { ...data, provider: 'serper' })} />
    </section>
    <section className="setting-group"><h3>Музыкальные сервисы</h3>
      <p className="control-text">Движок VK и Яндекс Музыки {state.network?.ruRunning ? 'запущен' : 'недоступен'}.
        Для обхода VPN выбери <code>resources/TwitchTuneWeb/twitchtune_RU.exe</code>.</p>
      <div className="segment music-services" aria-label="Музыкальный сервис">
        <Button aria-pressed={musicService === 'vk'} onClick={() => setMusicService('vk')}>VK Музыка</Button>
        <Button aria-pressed={musicService === 'yandex'} onClick={() => setMusicService('yandex')}>Яндекс Музыка</Button>
      </div>
      <Controls node={state.musicSettings?.[musicService]} control={control} />
    </section>
    <section className="setting-group"><h3>Оформление</h3>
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
    </section>
    <section className="setting-group"><h3>Оценка</h3><label className="check-row">
      <input type="checkbox" checked={preferences.beat} onChange={(event) => change({ beat: event.target.checked })} />Показывать «Трек / Бит»
    </label></section>
    <div className="integration-settings"><Controls node={state.settings} control={control} /></div>
    <div className="settings-footer"><Button kind="danger-text" onClick={() => action('quit')}>Завершить TwitchTune</Button></div>
  </section>;
}
