const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const Daybook = require('../daybook.js');

const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8');
function section(start, stop) {
  const a = html.indexOf(start), b = html.indexOf(stop, a);
  assert(a >= 0 && b > a, start);
  return html.slice(a, b);
}

const pending = [];
const timers = [];
const elements = {};
function $(id) {
  return elements[id] ??= {
    style: {}, writes: 0,
    set innerHTML(value) { this.html = value; this.writes++; },
  };
}
const identity = value => value;
const noop = () => {};
const context = vm.createContext({
  sessionJournal: {...Daybook.create(), unavailable: noop, refreshPeriod: noop},
  $, $activeCount: $('count'), $activeSessions: $('active'), activeSessions: [],
  _pausedSessions: {}, _recentEndedSessions: [], updateKillButton: noop,
  _updateMsgInput: noop, renderMissionControl: noop, renderSessionThreads: noop, detectBasiliskSession: noop,
  sessionName: s => s.name, sessionKind: () => 'Custom', kindColor: identity,
  cleanPromptPreview: identity, escHtml: identity, humanizeAgent: identity,
  formatDuration: identity, console: {error: noop},
  api: (_, url) => new Promise((resolve, reject) => pending.push({url, resolve, reject})),
  setTimeout: fn => timers.push(fn), refreshFiles: () => pending.push('files'),
});
vm.runInContext(section('function coalesceRefresh(', 'async function refreshFiles(') +
                section('const syncFiles =', '// Cheap fingerprint') +
                section('let sessionHistoryVersion', '// Live elapsed timer'), context);
const tick = () => new Promise(resolve => setImmediate(resolve));
const refresh = () => vm.runInContext('refreshSessions()', context);

(async () => {
  for (let i = 0; i < 100; i++) context.scheduleFileRefresh();
  assert.equal(timers.length, 1);
  timers.shift()();
  await tick();
  assert.deepEqual(pending.splice(0), ['files']);

  const first = refresh();
  await tick();
  for (let i = 0; i < 100; i++) refresh();
  assert.equal(pending.length, 1);
  const row = {id: 'a', name: 'First', prompt: 'notes', status: 'completed'};
  pending.shift().resolve({active: [], history: [row], history_version: 'v1'});
  await tick();
  assert.equal(pending.length, 1, 'one trailing refresh for changes during a request');
  assert.match(pending[0].url, /history_version=v1/);
  const [saved] = context.sessionJournal.select();
  assert.equal(saved.name, 'First');
  pending.shift().resolve({active: [row], history_version: 'v1'});
  await first;
  assert.equal(context._recentEndedSessions.length, 0);
  assert.equal(context.sessionJournal.select({status: 'live'})[0].name, 'First');
  const ended = refresh();
  await tick();
  pending.shift().resolve({active: [], history_version: 'v1'});
  await ended;
  assert.equal(context._recentEndedSessions[0].id, 'a');
  assert.equal(context.sessionJournal.select({status: 'live'}).length, 0);
  assert.equal(context.sessionJournal.select()[0], saved, 'deltas keep the existing saved record');
  const failed = refresh();
  await tick();
  pending.shift().reject(new Error('disconnected'));
  await failed;
  assert.equal($('count').textContent, 'ERR');
  const recovered = refresh();
  await tick();
  pending.shift().resolve({active: [], history: [], history_version: 'v2'});
  await recovered;
  assert.equal($('count').textContent, 0);
  assert.equal(context.sessionJournal.select().length, 0);
  assert.equal(context._recentEndedSessions.length, 0);
  assert.equal((html.match(/setInterval\([^\n]*refreshSessions/g) || []).length, 1);
})().catch(error => { console.error(error); process.exitCode = 1; });
