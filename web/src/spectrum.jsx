import React, { useEffect, useRef } from 'react';

export const BANDS = 28;
const BASS_BANDS = 7;
const SILENCE = Object.freeze(Array(BANDS).fill(0));

export function smoothSpectrum(levels, targets, elapsed) {
  const rise = 1 - Math.exp(-elapsed / 20);
  const fall = 1 - Math.exp(-elapsed / 74);
  let changed = false;
  for (let i = 0; i < levels.length; i++) {
    const target = targets?.[i] ?? 0;
    const distance = target - levels[i];
    if (Math.abs(distance) > .002) {
      levels[i] += distance * (distance > 0 ? rise : fall);
      changed = true;
    } else if (distance !== 0) {
      levels[i] = target;
      changed = true;
    }
  }
  return changed;
}

export function useLiveSpectrum(ready) {
  const spectrum = useRef(SILENCE);
  useEffect(() => {
    if (!ready) return;
    let source;

    function close() {
      source?.close();
      source = null;
      spectrum.current = SILENCE;
    }

    function sync() {
      if (document.hidden) {
        close();
        return;
      }
      if (source) return;
      source = new EventSource('/api/spectrum');
      source.onmessage = (event) => {
        try {
          const levels = JSON.parse(event.data);
          if (Array.isArray(levels) && levels.length === BANDS &&
              levels.every((level) => Number.isFinite(level) && level >= 0 && level <= 1)) {
            spectrum.current = levels;
          }
        } catch {
          spectrum.current = SILENCE;
        }
      };
      source.onerror = () => { spectrum.current = SILENCE; };
    }

    document.addEventListener('visibilitychange', sync);
    sync();
    return () => {
      document.removeEventListener('visibilitychange', sync);
      close();
    };
  }, [ready]);
  return spectrum;
}

export function SpectrumMeter({ spectrum, tint }) {
  const canvas = useRef(null);
  useEffect(() => {
    const element = canvas.current;
    const context = element.getContext('2d');
    if (!context) return;
    const levels = new Float32Array(BANDS);
    let last, frame, dirty = true;

    function resize() {
      const scale = Math.min(window.devicePixelRatio || 1, 2);
      element.width = Math.round(element.clientWidth * scale);
      element.height = Math.round(element.clientHeight * scale);
      dirty = true;
    }

    function draw(time) {
      const elapsed = last == null ? 16 : Math.min(50, time - last);
      last = time;
      dirty = smoothSpectrum(levels, spectrum.current, elapsed) || dirty;
      if (dirty && element.width && element.height) {
        context.clearRect(0, 0, element.width, element.height);
        context.fillStyle = tint;
        const step = element.width / BANDS;
        const baseline = Math.max(1, Math.round(element.height / 34));
        for (let i = 0; i < BANDS; i++) {
          const x = Math.floor(i * step);
          const width = Math.max(1, Math.floor((i + .73) * step) - x);
          const height = baseline + Math.round((element.height - baseline) * levels[i] ** 1.25);
          context.globalAlpha = i < BASS_BANDS ? 1 : .72;
          context.fillRect(x, element.height - height, width, height);
        }
        context.globalAlpha = 1;
        dirty = false;
      }
      frame = requestAnimationFrame(draw);
    }

    const observer = new ResizeObserver(resize);
    observer.observe(element);
    resize();
    frame = requestAnimationFrame(draw);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [spectrum, tint]);

  return <canvas ref={canvas} className="spectrum" role="img" aria-label="Спектр звука"
    title="Спектр играющей записи" />;
}
