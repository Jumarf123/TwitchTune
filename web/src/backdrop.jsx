import React, { useEffect, useRef } from 'react';
import { BANDS, smoothSpectrum } from './spectrum';
import { pixelScenes } from './themes';

function sceneInk(scene, u, v, phase, bass) {
  if (scene === 'horizon') {
    const front = Math.sin(u * 7 + phase) * (.16 + bass * .07) + Math.cos(u * 14 - phase * .4) * .08;
    return Math.max(0, .42 - Math.abs(v - front) * 2.1);
  }
  if (scene === 'meter') return Math.max(0, .13 - Math.abs(v) * .24);
  const wave = Math.sin(u * 2.4 + phase) * (.05 + bass * .06);
  const radius = Math.hypot(u * .95 + v * .23, (v - wave) * 1.36);
  const line = Math.min(Math.abs(radius - .69 - bass * .105), Math.abs(radius - .96));
  return Math.max(0, .46 - line * 3.8) * (.63 + .37 * Math.sin(u * 5 - v * 2 + phase) ** 2);
}

export function PixelBackdrop({ scene, motion, accent, playing, spectrum }) {
  const canvas = useRef(null);
  const signal = useRef(playing);
  const redraw = useRef(null);
  signal.current = playing;

  useEffect(() => {
    if (motion === 'off') return;
    const element = canvas.current;
    const context = element.getContext('2d');
    if (!context) return;
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const rgb = Number.parseInt(accent.replace('#', ''), 16);
    const pointer = { x: 0, y: 0, targetX: 0, targetY: 0, fade: 0, active: false };
    const smoothedLevels = new Float32Array(BANDS);
    let image, bounds;
    let phase = 0, last = null, frame = 0;

    function move(event) {
      if (event.pointerType !== 'mouse' || !bounds) return;
      pointer.active = true;
      pointer.targetX = event.clientX - bounds.left;
      pointer.targetY = event.clientY - bounds.top;
      if (pointer.fade < .01) {
        pointer.x = pointer.targetX;
        pointer.y = pointer.targetY;
      }
    }

    function leave(event) {
      if (!event.relatedTarget) pointer.active = false;
    }

    function draw(delta, animated) {
      if (!image) return;
      const width = bounds.width, height = bounds.height;
      const playing = signal.current;
      const pace = 1 - Math.exp(-delta / 155);
      if (animated) phase += delta / 4400;
      pointer.x += (pointer.targetX - pointer.x) * pace;
      pointer.y += (pointer.targetY - pointer.y) * pace;
      pointer.fade += (Number(animated && pointer.active) - pointer.fade) * pace;
      smoothSpectrum(smoothedLevels, animated && playing ? spectrum.current : null, delta);
      let bass = 0;
      for (let i = 0; i < 8; i++) bass = Math.max(bass, smoothedLevels[i]);
      const centerY = height * .54 + (pointer.y / height - .5) * 13 * pointer.fade;
      const scaleY = height * .5;
      const cellWidth = width / image.width, cellHeight = height / image.height;
      const spectrumOpacity = scene === 'meter' ? .22 : .14;
      for (let column = 0; column < image.width; column++) {
        const x = (column + .5) * cellWidth;
        const u = x / width * 2 - 1;
        const band = Math.floor(x / width * BANDS);
        const amplitude = smoothedLevels[band];
        const barHeight = amplitude ** 1.22 * .88;
        const bassShift = Math.sin(u * 9) * bass * .105;
        const glow = (1 - Math.abs(u) * .18) * (.035 + bass * .043);
        const cursorX = (x - pointer.x) ** 2;
        for (let row = 0; row < image.height; row++) {
          const y = (row + .5) * cellHeight;
          const v = (y - centerY) / scaleY - bassShift;
          const fade = Math.max(.22, 1 - Math.hypot(u * .32, v * .6));
          const ink = sceneInk(scene, u, v, phase, bass);
          const edge = Math.max(0, Math.min(1, (barHeight - Math.abs(v)) * 12));
          const cursor = pointer.fade > .002
            ? pointer.fade * Math.max(0, 1 - Math.sqrt(cursorX + (y - pointer.y) ** 2) / 138) : 0;
          const alpha = fade * (glow + ink * .26) + edge * amplitude * spectrumOpacity + cursor * cursor * .13;
          image.data[(row * image.width + column) * 4 + 3] = Math.min(.28, alpha) * 255;
        }
      }
      context.putImageData(image, 0, 0);
    }

    function animate(time) {
      if (document.hidden) {
        last = null;
        return;
      }
      draw(last === null ? 16 : Math.min(40, time - last), true);
      last = time;
      frame = requestAnimationFrame(animate);
    }

    function resize() {
      bounds = element.getBoundingClientRect();
      if (!bounds.width || !bounds.height) return;
      const step = bounds.width >= 1000 ? 12 : 9;
      element.width = Math.ceil(bounds.width / step);
      element.height = Math.ceil(bounds.height / step);
      element.style.setProperty('--pixel-width', bounds.width / element.width + 'px');
      element.style.setProperty('--pixel-height', bounds.height / element.height + 'px');
      image = context.createImageData(element.width, element.height);
      for (let i = 0; i < image.data.length; i += 4) {
        image.data[i] = rgb >> 16;
        image.data[i + 1] = (rgb >> 8) & 255;
        image.data[i + 2] = rgb & 255;
      }
      draw(16, false);
    }

    function restart() {
      cancelAnimationFrame(frame);
      last = null;
      if (motion === 'soft' && !reducedMotion.matches && !document.hidden) {
        frame = requestAnimationFrame(animate);
      } else {
        pointer.fade = 0;
        draw(500, false);
      }
    }

    redraw.current = () => {
      if (motion !== 'soft' || reducedMotion.matches) draw(500, false);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    reducedMotion.addEventListener('change', restart);
    document.addEventListener('visibilitychange', restart);
    window.addEventListener('pointermove', move, { passive: true });
    document.addEventListener('pointerout', leave);
    window.addEventListener('blur', leave);
    resize();
    restart();
    return () => {
      redraw.current = null;
      observer.disconnect();
      reducedMotion.removeEventListener('change', restart);
      document.removeEventListener('visibilitychange', restart);
      window.removeEventListener('pointermove', move);
      document.removeEventListener('pointerout', leave);
      window.removeEventListener('blur', leave);
      cancelAnimationFrame(frame);
    };
  }, [scene, motion, accent, spectrum]);

  useEffect(() => redraw.current?.(), [playing]);

  return motion === 'off' ? null : <canvas ref={canvas} className="pixel-backdrop"
    aria-hidden="true" data-scene={pixelScenes[scene] ? scene : 'meter'} data-playback={playing ? 'playing' : 'idle'} />;
}
