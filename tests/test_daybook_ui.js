const assert = require('node:assert/strict');
const {test} = require('node:test');
const Daybook = require('../daybook.js');

test('the brief counts overlapping sessions once in wall time and carries no record text', () => {
  const book = Daybook.create();
  const row = (id, start, end, status = 'completed') => ({
    id, name: 'Private draft', prompt: 'Original request', runtime: 'local', status,
    start_time: `2026-07-10T${start}:00Z`, end_time: end && `2026-07-10T${end}:00Z`,
  });
  book.update({history: [
    row('a', '09:00', '10:00'), row('b', '09:15', '09:45'), row('c', '09:30', '10:30'),
    row('d', '10:30', '11:00'), row('e', '11:30', '11:40', 'private status'),
    row('f', '12:00', '11:50', 'error'), row('g', '13:00', null, 'interrupted'),
  ]});
  // Two continuous hours, a gap, then ten minutes. The fourth start touches an end.
  assert.deepEqual(Daybook.brief(book.select()), {
    format: 'kaiken-session-brief-v1', sample: false, sessions: 7, live: 0,
    statuses: {completed: 4, other: 1, error: 1, interrupted: 1},
    timing: {sessions: 5, total_ms: 11400000, occupied_ms: 7800000, parallel_ms: 2700000, peak: 3},
  });
});

test('search follows the live session during delta polls and the saved copy after it ends', () => {
  const book = Daybook.create();
  const old = {id: 'old', name: 'Spring catalog', status: 'completed', runtime: 'codex',
    start_time: '2026-03-08T23:49:00', end_time: '2026-03-09T00:12:00'};
  const yesterday = {id: 'other', name: 'Catalog', start_time: '2026-03-07T23:59:59'};
  book.update({active: [], history: [old, yesterday]});
  const filters = {query: 'CATALOG spring', from: '2026-03-08', through: '2026-03-08', runtime: 'codex'};
  assert.equal(book.select(filters).length, 1);
  assert.equal(book.select({query: '"spring catalog" codex'}).length, 1);
  assert.equal(book.select({query: '"catalog spring"'}).length, 0);
  book.update({active: [{...old, status: 'running', elapsed: 40}]});
  const current = book.select();
  assert.equal(current.length, 2);
  assert.equal(book.select({...filters, status: 'completed'}).length, 0);
  assert.equal(Daybook.brief(current).timing.sessions, 0, 'never count a stale end time');
  book.update({active: []});
  assert.equal(Daybook.brief(book.select(filters)).timing.occupied_ms, 1380000);
  book.update({active: [], history: []});
  assert.equal(book.select().length, 0);
});

test('overnight review uses local start times, not a fixed duration or clipped end times', () => {
  const book = Daybook.create();
  const now = new Date(2026, 2, 8, 9).getTime();
  const starts = ['07T17:59', '07T18:00', '08T00:00', '08T05:59', '08T06:00'];
  book.update({history: starts.map((start, i) => ({
    id: String(i), start_time: `2026-03-${start}:00`, status: 'completed',
    end_time: i === 3 ? '2026-03-08T06:09:00' : null,
  }))});
  const lastNight = book.select({period: 'night', now});
  assert.deepEqual(lastNight.map(row => row.id), ['3', '2', '1']);
  assert.equal(Daybook.brief(lastNight).timing.occupied_ms, 600000);
  assert.deepEqual(book.select({period: 'yesterday', now}).map(row => row.id), ['1', '0']);
  assert.equal(book.select({from: '2026-03-07', through: '2026-03-08'}).length, 5);
});
