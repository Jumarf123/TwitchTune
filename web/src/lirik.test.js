import test from 'node:test';
import assert from 'node:assert/strict';
import { lirikSections } from './lirik.js';

test('compresses doubled Lirik breaks, keeps repeats and credits', () => {
  const lines = ['Один', 'Два', 'Три', 'Четыре', 'Один', 'Два', 'Три', 'Четыре'];
  const source = ['[припев: Исполнитель]', ...lines, '[куплет 2]', 'Отдельная строка'].join('\r\n\r\n');
  const sections = lirikSections(source);
  assert.equal(sections.length, 2);
  assert.equal(sections[0].heading, 'Припев');
  assert.equal(sections[0].artist, 'Исполнитель');
  assert.deepEqual(sections[0].stanzas, [lines.slice(0, 4), lines.slice(4)]);
  assert.equal(sections[1].heading, 'Куплет 2');
  assert.deepEqual(sections[1].stanzas, [['Отдельная строка']]);
});

test('preserves ordinary stanzas, inline brackets, punctuation and mixed languages', () => {
  const sections = lirikSections('One\nTwo [echo]\nThree\n\nЧетыре!\nПять…\n\n[Chorus | Artist]\nHi');
  assert.deepEqual(sections[0].stanzas, [['One', 'Two [echo]', 'Three'], ['Четыре!', 'Пять…']]);
  assert.deepEqual(sections[1], { heading: 'Chorus', artist: 'Artist', stanzas: [['Hi']] });
});

test('keeps every line of a long passage without a trailing orphan', () => {
  const lines = Array.from({ length: 13 }, (_, index) => String(index));
  const [{ stanzas }] = lirikSections(lines.join('\n\n'));
  assert.deepEqual(stanzas.map(group => group.length), [4, 4, 5]);
  assert.deepEqual(stanzas.flat(), lines);
});
