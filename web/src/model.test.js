import assert from 'node:assert/strict';
import { test } from 'node:test';
import { draftFor, relevantMatch, totalScore } from './model.js';

const criteria = ['text', 'beat', 'flow', 'vibe', 'mix'].map((key) => [key]);
test('matches the original 1–6 criteria and half-up /66 total', () => {
  const scores = { text: 3, beat: 5, flow: 4, vibe: 6, mix: 4 };
  assert.equal(totalScore(criteria, scores), 48);
  assert.equal(totalScore(criteria, scores, false), 52);
  assert.equal(totalScore(criteria, { ...scores, text: null }), null);
  assert.equal(totalScore(criteria, { ...scores, beat: '5' }), null);
});
test('keeps instrumental scores separate and default text state compatible', () => {
  assert.equal(draftFor({ textDefault: false }).textEnabled, false);
  const draft = draftFor({ review: { mode: 'beat', version: 2, scores: { drums: 6 } } });
  assert.equal(draft.mode, 'beat');
  assert.deepEqual(draft.beat, { drums: 6 });
  assert.deepEqual(draft.track, {});
});
test('history search uses original title and track name', () => {
  assert.equal(relevantMatch({ title: 'Имя · Название', track: 'Название' }, ' название '), true);
});
