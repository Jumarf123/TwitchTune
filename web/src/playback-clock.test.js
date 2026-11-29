import assert from 'node:assert/strict';
import { test } from 'node:test';
import { playbackAnchor, playbackPosition } from './playback-clock.js';

const sample = { position: 1000, duration: 5000, playing: true, transportRevision: 0 };

test('the playhead advances between responses and corrects small drift without a jump', () => {
  const anchor = playbackAnchor(null, sample, 100);
  assert.equal(playbackPosition(anchor, 300), 1200);
  const refreshed = playbackAnchor(anchor, { ...sample, position: 1160 }, 300);
  assert.equal(playbackPosition(refreshed, 300), 1200);
  assert.equal(playbackPosition(refreshed, 950), 1810);
  const laterAligned = playbackAnchor(anchor, { ...sample, position: 700 }, 300);
  assert(playbackPosition(laterAligned, 350) > playbackPosition(laterAligned, 300));
});

test('seek and pause apply measured positions and stalled samples stay bounded', () => {
  const anchor = playbackAnchor(null, sample, 100);
  assert.equal(playbackPosition(anchor, 2100), 2050);
  const seek = playbackAnchor(anchor, { ...sample, position: 4400, transportRevision: 1 }, 400);
  assert.equal(playbackPosition(seek, 400), 4400);
  assert.equal(playbackPosition(seek, 1200), 5000);
  const pause = playbackAnchor(seek, { ...sample, position: 4500, playing: false }, 600);
  assert.equal(playbackPosition(pause, 900), 4500);
});
