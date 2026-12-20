import React, { createContext, useContext, useEffect, useRef, useState } from 'react';
import { AudioLines, Check, Disc3, GripHorizontal, Music2, X, ZoomIn } from 'lucide-react';
import { trackName } from './model';

export const ArtworkPreviewContext = createContext(null);

export function Button({ children, kind = '', className = '', icon: Icon, ...props }) {
  return <button type="button" className={'button ' + kind + ' ' + className} {...props}>
    {Icon && <Icon size={16} aria-hidden="true" />}{children}
  </button>;
}

export function IconButton({ icon: Icon, label, className = '', ...props }) {
  return <Button aria-label={label} title={label} className={'icon-button ' + className} {...props}>
    <Icon size={18} aria-hidden="true" />
  </Button>;
}

export function Artwork({ row, className = '' }) {
  const open = useContext(ArtworkPreviewContext);
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [row?.id, row?.cover]);
  const classes = 'artwork ' + className;
  if (!row?.cover || failed) return <div className={classes} aria-hidden="true">
    <Disc3 className="record-mark" strokeWidth={1.3} />
  </div>;
  const src = '/api/cover/' + encodeURIComponent(row.id);
  const name = trackName(row);
  const image = <img src={src} alt="" loading="lazy" onError={() => setFailed(true)} />;
  if (!open) return <div className={classes}>{image}</div>;
  return <button type="button" className={classes} aria-label={'Открыть обложку «' + name + '»'}
    aria-haspopup="dialog" title="Открыть обложку" onClick={() => open({ src, name })}>
    {image}
    <ZoomIn className="artwork-zoom" size={15} aria-hidden="true" />
  </button>;
}

export function ArtworkPreview({ artwork, onClose }) {
  const [failed, setFailed] = useState(false);
  return <Modal title={'Обложка · ' + artwork.name} onClose={onClose} className="cover-dialog">
    {failed ? <p role="status">Обложка недоступна.</p> :
      <img src={artwork.src} alt={'Обложка «' + artwork.name + '»'} onError={() => setFailed(true)} />}
  </Modal>;
}

export function Empty({ title, body, icon: Icon = Music2, children }) {
  return <div className="empty">
    <span className="empty-icon"><Icon size={25} strokeWidth={1.5} /></span>
    <strong>{title}</strong>
    {body && <p>{body}</p>}
    {children}
  </div>;
}

export function Modal({ title, onClose, children, wide = false, modeless = false, className = '' }) {
  const ref = useRef(null);
  const onCloseRef = useRef(onClose);
  const drag = useRef(null);
  const moved = useRef(false);
  onCloseRef.current = onClose;

  function move(left, top) {
    const dialog = ref.current;
    const margin = 8;
    const maxX = Math.max(margin, document.documentElement.clientWidth - dialog.offsetWidth - margin);
    const maxY = Math.max(margin, window.innerHeight - dialog.offsetHeight - margin);
    Object.assign(dialog.style, {
      left: Math.round(Math.min(Math.max(left, margin), maxX)) + 'px',
      top: Math.round(Math.min(Math.max(top, margin), maxY)) + 'px',
      right: 'auto', bottom: 'auto',
    });
    moved.current = true;
  }

  function begin(event) {
    if (!modeless || event.button !== 0 || event.target.closest('button')) return;
    const { left, top } = ref.current.getBoundingClientRect();
    drag.current = { id: event.pointerId, x: event.clientX - left, y: event.clientY - top };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function dragWindow(event) {
    if (drag.current?.id === event.pointerId) move(event.clientX - drag.current.x, event.clientY - drag.current.y);
  }

  function end(event) {
    if (drag.current?.id === event.pointerId) drag.current = null;
  }

  function moveByKeyboard(event) {
    if (event.target !== event.currentTarget) return;
    const directions = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
    const delta = directions[event.key];
    if (!delta) return;
    event.preventDefault();
    const { left, top } = ref.current.getBoundingClientRect();
    const step = event.shiftKey ? 40 : 12;
    move(left + delta[0] * step, top + delta[1] * step);
  }
  useEffect(() => {
    const dialog = ref.current;
    if (modeless) dialog.show();
    else dialog.showModal();
    const cancel = (event) => { event.preventDefault(); onCloseRef.current(); };
    const dismiss = (event) => {
      if (modeless && event.key === 'Escape' && dialog.contains(document.activeElement)) onCloseRef.current();
    };
    const clamp = () => {
      if (moved.current) {
        const { left, top } = dialog.getBoundingClientRect();
        move(left, top);
      }
    };
    const observer = modeless ? new ResizeObserver(clamp) : null;
    observer?.observe(dialog);
    if (modeless) window.addEventListener('resize', clamp);
    dialog.addEventListener('cancel', cancel);
    dialog.addEventListener('keydown', dismiss);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', clamp);
      dialog.removeEventListener('cancel', cancel);
      dialog.removeEventListener('keydown', dismiss);
      dialog.close();
    };
  }, [modeless]);
  return <dialog ref={ref} className={'modal ' + (wide ? 'wide ' : '') + (modeless ? 'modeless ' : '') + className}
    aria-label={title}>
    <header className={'modal-head' + (modeless ? ' drag-handle' : '')}
      tabIndex={modeless ? 0 : undefined} aria-label={modeless ? 'Переместить окно стрелками' : undefined}
      onPointerDown={modeless ? begin : undefined} onPointerMove={modeless ? dragWindow : undefined}
      onPointerUp={modeless ? end : undefined} onLostPointerCapture={modeless ? end : undefined}
      onKeyDown={modeless ? moveByKeyboard : undefined}>
      <h2>{modeless && <GripHorizontal size={17} aria-hidden="true" />}{title}</h2>
      <IconButton icon={X} label="Закрыть" onClick={onClose} />
    </header>
    <div className="modal-content">{children}</div>
  </dialog>;
}

function Field({ node, control }) {
  const [value, setValue] = useState(node.value ?? '');
  const editing = useRef(false);
  const lastSent = useRef(node.value);
  useEffect(() => {
    if (!editing.current && !node.password) {
      setValue(node.value ?? '');
      lastSent.current = node.value;
    }
  }, [node.value, node.password]);
  function commit() {
    if (value !== lastSent.current && (!['number', 'range'].includes(node.type) || value !== '')) {
      lastSent.current = value;
      control(node.id, 'set', value);
    }
  }
  const attrs = {
    value, onChange: (event) => setValue(event.target.value),
    onFocus: () => { editing.current = true; },
    onBlur: () => { editing.current = false; commit(); },
    onKeyDown: (event) => {
      if (event.key === 'Enter' && node.type !== 'textarea') {
        event.preventDefault();
        commit();
        control(node.id, 'enter');
      }
    },
    disabled: node.disabled, readOnly: node.readOnly, placeholder: node.placeholder,
    'aria-label': node.label || node.placeholder || 'Значение',
  };
  return <label className="control-field">
    {node.label && node.label !== node.placeholder && <span>{node.label}</span>}
    {node.type === 'textarea' ? <textarea {...attrs} rows={node.readOnly ? 5 : 3} /> : <input {...attrs}
      type={node.password ? 'password' : node.type === 'input' ? 'text' : node.type}
      min={node.min} max={node.max ?? node.maxLength} step={node.step} maxLength={node.maxLength} autoComplete="off" />}
    {node.suffix && <small>{node.suffix}</small>}
  </label>;
}

function Choice({ node, control }) {
  const [index, setIndex] = useState(node.value);
  useEffect(() => setIndex(node.value), [node.value]);
  return <label className="control-field">
    {node.label && <span>{node.label}</span>}
    <select aria-label={node.label || 'Выбрать значение'} value={index} disabled={node.disabled || !node.options.length}
      onChange={(event) => {
        const next = Number(event.target.value);
        setIndex(next);
        control(node.id, 'set', next).then((ok) => { if (!ok) setIndex(node.value); });
      }}>
      {index < 0 && <option value={-1}>Выбрать</option>}
      {node.options.map((label, value) => <option key={value} value={value}>{label}</option>)}
    </select>
  </label>;
}

export function Controls({ node, control }) {
  if (!node) return null;
  const children = node.children?.map((child, index) => <Controls key={child?.id ?? index} node={child} control={control} />);
  switch (node.type) {
    case 'row': return <div className="control-row">{children}</div>;
    case 'stack': return <div className="control-stack">{children}</div>;
    case 'group': return <section className="setting-group"><h3>{node.label}</h3>{children}</section>;
    case 'text': return <p className="control-text">{node.text}</p>;
    case 'button':
      return <Button kind={node.primary ? 'primary' : 'secondary'} disabled={node.disabled}
        aria-pressed={node.toggle ? node.checked : undefined} icon={node.toggle && node.checked ? Check : undefined}
        onClick={() => control(node.id, node.op || 'click')}>{node.label.replace(/^&/, '')}</Button>;
    case 'input': case 'number': case 'range': case 'textarea': return <Field node={node} control={control} />;
    case 'progress': return <progress value={Math.max(0, node.value)} max={node.max || 100} aria-label={node.label || 'Прогресс'} />;
    case 'select': return <Choice key={node.id} node={node} control={control} />;
    case 'list': return <ul className="projected-list" aria-label={node.label || 'Записи'}>
      {node.options.map((item, index) => <li key={index}>
        {item.checkable && <input type="checkbox" aria-label={'Добавить ' + item.label} checked={item.checked}
          disabled={node.disabled} onChange={(event) => control(node.id, 'check', { index, checked: event.target.checked })} />}
        <button type="button" disabled={node.disabled || item.disabled}
        aria-pressed={node.value === index} onClick={() => control(node.id, 'select', index)}
        onDoubleClick={() => control(node.id, 'activate', index)}
        onKeyDown={(event) => { if (event.key === 'Enter') { event.preventDefault(); control(node.id, 'activate', index); } }}>
        {item.label}
      </button></li>)}</ul>;
    case 'tabs': return <div className="control-stack"><div className="control-row">
      {node.options.map((label, index) => <Button key={index} aria-pressed={node.value === index}
        onClick={() => control(node.id, 'set', index)}>{label}</Button>)}</div>{children}</div>;
    default: return null;
  }
}

export function Logo() {
  return <div className="brand">
    <span className="brand-mark"><AudioLines size={20} strokeWidth={2.2} aria-hidden="true" /></span>
    <svg className="eclipse-mark" aria-hidden="true" width="46" height="44" viewBox="0 0 52 48" fill="none" stroke="currentColor">
      <path d="M26 2 47 37 5 37Z M26 46 7 19 45 19Z" strokeWidth="1.25" />
      <path d="M4 26Q25 6 48 26Q26 43 4 26Z" fill="var(--base)" strokeWidth="1.6" />
      <circle cx="26" cy="25" r="7" strokeWidth="2" /><circle cx="26" cy="25" r="3" fill="currentColor" />
      <path d="M26 12V0M14 15 8 8m30 7 6-7M1 26h6m38 0h6" />
    </svg>
    <span>Twitch<span className="brand-accent">Tune</span></span>
  </div>;
}
