import React from 'react';
import { AudioLines, LoaderCircle, RotateCcw, Undo2, WandSparkles } from 'lucide-react';
import { Button } from './ui';
import { clock } from './model';
import './transcript.css';

const stamp = seconds => clock(seconds).padStart(5, '0');
const span = part => stamp(part.start) + '-' + stamp(part.end);
const describe = voice => voice === '?' ? 'Голос не определён' :
  voice.includes('+') ? 'Вместе · голоса ' + voice.split('+').join(' и ') : 'Голос ' + voice;

function annotated(parts) {
  const seen = new Set();
  const timeline = [];
  let previous;
  const sections = parts.map(part => {
    const { voice } = part;
    if (part.draft || voice === '0') return part;
    const last = timeline.at(-1);
    if (last && last.voice === voice && last.end === part.start) last.end = part.end;
    else timeline.push({ ...part });
    let label = describe(voice);
    const change = previous && previous !== voice;
    if (change && voice !== '?' && !voice.includes('+')) {
      label = (seen.has(voice) ? 'Возвращается голос ' : 'Вступает голос ') + voice;
    }
    voice.split('+').forEach(id => seen.add(id));
    previous = voice;
    return { ...part, label, change };
  });
  return { sections, timeline };
}

function Words({ text }) {
  return text.split(/\[\[([^\[\]\n]+)\]\]/g).map((value, i) => i % 2 ?
    <span key={i} className="transcript-alt" title="Менее вероятный вариант">({value})</span> : value);
}

function Sheet({ result, position, seek, fontSize, refine }) {
  const { sections, timeline } = annotated(result.parts);
  const time = part => position == null ? <span className="transcript-time">{span(part)}</span> :
    <button className="transcript-time" onClick={() => seek(part.start)}
      title={'Перейти к ' + stamp(part.start)}>{span(part)}</button>;
  return <div className="transcript-sheet" tabIndex={0} role="region" aria-label="Расшифровка трека"
    style={{ fontSize }}>
    {sections.map(part => <section key={part.start}
      aria-current={position != null && position >= part.start && position < part.end ? 'time' : undefined}>
      <h3>{part.draft ? <span className="transcript-time">Первые строки</span> : time(part)}<strong>{part.section}</strong>
        {part.label && <span className={part.change ? 'voice-entry' : ''}>{part.label}</span>}
        {refine && <button className="transcript-fix" title="Переслушать только этот фрагмент"
          aria-label={'Уточнить ' + span(part)} onClick={() => refine(part.start)}><WandSparkles size={14} /></button>}
      </h3>
      {part.text && <p dir="auto"><Words text={part.text} /></p>}
      {part.unclear && <small>Codex сомневается в этом фрагменте</small>}
    </section>)}
    {result.duration && <h3><span className="transcript-time">{stamp(result.duration)}</span>Конец</h3>}
    {!!result.duration && !!timeline.length && <div className="transcript-voices"><h3>По голосам</h3>
      {timeline.map(part => <div key={part.start}>{time(part)} {describe(part.voice)}</div>)}</div>}
  </div>;
}

export function Transcript({ row, result, job, action, position, fontSize, ready }) {
  const effort = 'medium';
  const own = job?.id === row.id ? job : {};
  const busy = job?.busy;
  const sheet = own.preview?.length ? { parts: own.preview } : result;
  const legacy = result && !result.speed;
  const mode = ['login', 'install', 'update'].includes(own.action) ? own.action : 'start';
  const label = { login: 'Войти и распознать', install: 'Установить Codex и распознать',
    update: 'Обновить Codex и распознать', start: result ? 'Повторить' : 'Распознать трек' }[mode];
  const submit = (operation, start) => action('lyrics-transcribe', { id: row.id, mode, operation, start, effort });
  const primary = () => submit(own.operation, own.start);
  const refine = result && !busy && mode === 'start' ? start => submit('improve', start) : null;
  return <div className="lyrics-result transcript">
    <div className="transcript-tools">
      <div role="status">{busy ? <><LoaderCircle size={15} className="transcript-spin" />{
        own.message || 'Распознаётся другой трек…'}</> :
        <>{result ? 'GPT-6.3 Astra · ' + result.elapsed + ' с' + (result.edits ? ' · правка' : ' · ' + result.passes + (result.passes === 1 ? ' проход' : ' прохода')) : 'Codex · GPT-6.3 Astra'}</>}</div>
      {own.online?.found && !own.online.used && <Button kind="secondary"
        onClick={() => action('lyrics-online-use', { id: row.id })}>Найден текст</Button>}
      {own.busy ? !own.auto && <Button onClick={() => action('lyrics-transcribe-stop', { id: row.id })}>Остановить</Button> :
        result && !busy && <div className="transcript-buttons">
          {mode === 'start' ? <>
            {result.previous && <Button icon={Undo2} aria-label="Отменить улучшение" title="Вернуть предыдущую версию текста"
              onClick={() => submit('undo')} />}
            <Button icon={WandSparkles} kind="secondary" title="Переслушать сомнительные места"
              onClick={() => refine()}>Улучшить результат</Button>
            <Button icon={RotateCcw} title="Распознать весь трек заново" aria-label="Распознать заново"
              onClick={() => submit()} />
          </> : <Button onClick={primary}>{label}</Button>}
        </div>}
    </div>
    {!busy && <div className="transcript-mode">
      <span>Codex · Medium</span>
      <span>{own.online?.searching ? 'Параллельно ищем опубликованный текст · до 55 с' :
        result?.effort ? 'Текущий текст · ' + result.effort : 'Скорость записи · 76%'}</span>
    </div>}
    {legacy && !busy && mode === 'start' && <div className="transcript-upgrade">
      <span>Этот текст получен в старом режиме.</span>
      <Button kind="secondary" icon={AudioLines} onClick={() => submit()}>Распознать на 76%</Button>
    </div>}
    {own.busy && own.background && <p className="control-text">Можно закрыть окно. Auto продолжит поиск в фоне и сохранит текст для этого трека.</p>}
    {own.busy && own.auto && !own.background && <p className="control-text">{own.message?.includes('Проверяем Genius') ?
      'Если текст сразу найдётся, запускать Codex не потребуется.' :
      'Medium · Поиск в сети до 55 с. Когда текст найдётся, остальные задачи остановятся.'}</p>}
    {own.busy && own.online?.searching && <p className="control-text">Параллельно ищем текст · до 55 с</p>}
    {!sheet && own.busy && !own.message?.includes('Проверяем Genius') && <div className="transcript-start"><p>Строки появятся по мере распознавания.</p></div>}
    {!sheet && !own.busy && <div className="transcript-start">
      <h3>Текст по записи</h3>
      <p>Codex получит звук этого трека через твой аккаунт. Слова останутся на исходных языках.
        Первый проход идёт на скорости 76% без повторного сжатия. Время в тексте соответствует обычной скорости. Спорные места проверяются отдельно, до четырёх проходов с учётом первого. Они расходуют лимит Codex.</p>
      <p>Смена голоса отмечается у времени вступления. <span className="transcript-alt">(В скобках)</span> — второй вариант слова.</p>
      <p>Для поиска текста Codex и подключённые поисковые сервисы получают название, публичную ссылку SoundCloud и короткую фразу из записи.</p>
      {!row.playable && <p>Сначала дождись загрузки трека.</p>}
      {!busy && <Button kind="primary" icon={AudioLines} disabled={!ready || !row.playable} onClick={primary}>{label}</Button>}
    </div>}
    {(own.error || result?.notice) && <p className="transcript-note" role="alert">{own.error || result.notice}</p>}
    {(mode === 'install' || mode === 'update') && !busy &&
      <p className="control-text">Приложение загрузит отдельную копию Codex CLI из официального выпуска OpenAI для Windows x64.</p>}
    {sheet && <Sheet result={sheet} refine={refine} position={position} fontSize={fontSize}
      seek={start => action('seek', { position: start * 1000, trackId: row.id })} />}
  </div>;
}
