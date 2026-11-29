import assert from 'node:assert/strict';
import { test } from 'node:test';
import { rankedRows, rankingPeriod } from './ranking.js';

test('week begins on Monday and month ends at the start of the next month', () => {
  const today = new Date(2026, 10, 29, 13, 30);
  assert.deepEqual(rankingPeriod('week', null, today), {
    start: +new Date(2026, 10, 23) / 1000, end: +new Date(2026, 10, 30) / 1000,
  });
  assert.deepEqual(rankingPeriod('month', null, today), {
    start: +new Date(2026, 10, 1) / 1000, end: +new Date(2026, 11, 1) / 1000,
  });
});

test('older scores are ranked on the same scale and keep their first rating window', () => {
  const rows = [
    { id: 'old', rating: 66, rating_scale: 66, rated_at: 19, finished_at: 41 },
    { id: 'current', rating: 60, rating_scale: 66, rated_at: 20 },
    { id: 'legacy', rating: 10, rating_scale: 10, finished_at: 30 },
    { id: 'unrated', rating: null, rated_at: 30 },
  ];
  assert.deepEqual(rankedRows(rows, { start: 20, end: 50 }).map((row) => row.id), ['legacy', 'current']);
});
