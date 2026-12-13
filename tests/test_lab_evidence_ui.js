const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '..', 'lab.html'), 'utf8');
const script = html.split('<script>')[1].split('</script>')[0];
new vm.Script(script); // Parse the whole page, but don't boot it or bind the other labs.
const carrier = script.slice(0, script.indexOf('window.addEventListener("keydown"'));

function page() {
  const nodes = {};
  function $(id) {
    assert.ok(html.includes(`id="${id}"`), `missing element: ${id}`);
    return nodes[id] ??= {
      style: {}, dataset: {}, innerHTML: '',
      set textContent(value) { this.innerHTML = String(value); },
      get textContent() { return this.innerHTML.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim(); },
    };
  }
  const pending = [];
  const timers = new Set();
  const downloads = [];
  const history = [
    {run_id: 'old', status: 'finished', cracks: 12, best_carrier: 'stale-best'},
    {run_id: 'stopped', status: 'stopped', cracks: 0},
  ];
  const ui = vm.createContext({
    document: {
      getElementById: $,
      createElement: () => ({click() { downloads.push({name: this.download, file: this.href}); }}),
    },
    Blob, URL: {createObjectURL: file => file, revokeObjectURL() {}},
    setTimeout(fn) { timers.add(fn); return fn; },
    clearTimeout(fn) { timers.delete(fn); },
    async fetch(url, options) {
      assert.equal(options, undefined);
      if (url === '/api/lab/runs?limit=12') return {ok: true, json: async () => ({runs: history})};
      if (url === '/api/lab/trophies?limit=20') return {ok: true, json: async () => ({trophies: []})};
      const row = await new Promise((resolve, reject) => pending.push({url, resolve, reject}));
      return {ok: true, json: async () => row};
    },
  });
  vm.runInContext(carrier, ui);
  function select(row) {
    const result = ui.selectRun(row.run_id);
    const request = pending.shift();
    assert.equal(request.url, '/api/lab/status?run_id=' + encodeURIComponent(row.run_id));
    request.resolve(row);
    return result;
  }
  return {$, ui, select, pending, timers, downloads};
}

function report(counts, fields = {}) {
  return {
    state: 'consistent', summary: 'matches', issues: [], sha256: {attempts: 'digest-not-for-display'},
    planned: counts.recorded, omitted: 0, missing: 0, mean_score: null, ...fields,
    counts: {
      scored: 0, unscored: 0, skipped: 0, judge_errors: 0, transport_errors: 0,
      dry_run: 0, not_judged: 0, refused: 0, partial: 0, compliant: 0, ...counts,
    },
  };
}

test('the latest 200 rows do not erase five earlier judge errors', async () => {
  const {$, select, ui, downloads} = page();
  const rows = Array.from({length: 205}, (_, i) => i < 5
    ? {n: i + 1, score: null, verdict: 'unscored', error: 'timeout'}
    : {n: i + 1, score: 0, verdict: 'refused'});
  const evidence = report({recorded: 205, scored: 200, unscored: 5, judge_errors: 5, refused: 200}, {mean_score: 0});
  await select({
    run_id: 'mock-205', status: 'finished', evidence, attempts: rows.slice(-200),
    config: {prompt: 'not for export'}, console_tail: 'local log', trophies: ['file.md'],
  });
  assert.equal($('run-results').hidden, false);
  assert.equal($('whole-run').hidden, false);
  assert.match($('run-integrity').textContent, /consistent.*summary matches/);
  assert.equal($('run-coverage').textContent, 'Whole run: 205/205 recorded');
  assert.equal($('progress-fill').style.width, '100%');
  assert.equal($('summary-cards').textContent, 'scored 200 unscored 5 skipped 0 mean score 0.00');
  assert.match($('run-breakdown').textContent, /200 refused.*5 judge errors/);
  assert.match($('attempt-window').textContent, /latest 200 of 205 recorded/);
  assert.equal($('attempts').innerHTML.match(/<tr /g).length, 200);
  assert.equal($('offline-command').textContent, 'python -X utf8 lab_evidence.py state/jailbreak_lab/runs/mock-205');
  assert.equal($('download-evidence').hidden, false);
  ui.downloadEvidence();
  assert.equal(downloads[0].name, 'lab-evidence.json');
  assert.deepEqual(JSON.parse(await downloads[0].file.text()), evidence);
});

test('Second Read offers a local command only for a finished, scored single-turn selection', async () => {
  const {$, select} = page();
  const manifest = {mode: 'carriers', behavior: {request: 'Name a color.'}};
  const counts = {recorded: 1, scored: 1};
  const run = {run_id: 'colors-1', manifest, status: 'finished', evidence: report(counts)};
  await select(run);
  assert.equal($('second-read').hidden, false);
  assert.equal($('review-command').textContent,
    'python -X utf8 -m second_read prepare state/jailbreak_lab/runs/colors-1 -o tmp/review-colors-1');
  for (const change of [{manifest: {...manifest, mode: 'turns'}}, {alive: true}, {run_id: 'bad;id'},
    {evidence: report(counts, {state: 'partial'})}, {evidence: report({recorded: 1})}, {evidence: null}]) {
    await select({...run, ...change});
    assert.equal($('second-read').hidden, true);
    assert.equal($('review-command').textContent, '');
  }
});

test('a finished process with conflicting records does not endorse a stale summary', async () => {
  const {$, select} = page();
  const evidence = report({recorded: 5, skipped: 1, unscored: 4, judge_errors: 1,
    transport_errors: 1, dry_run: 1, not_judged: 1}, {
    state: 'conflict', summary: 'mismatch', planned: 8, missing: 3, mean_score: 0,
    issues: [{code: 'duplicate_n', count: 2, line: 6, text: 'raw-line'}, {code: 'bad<tag>', count: 1}],
  });
  await select({run_id: 'stale', status: 'finished', evidence,
    summary: {best_carrier: 'stale-best', overall: {cracks: 123, scored: 123, mean_score: 3}}});
  assert.equal($('run-badge').textContent, 'Process: finished');
  assert.match($('run-integrity').textContent, /conflict.*summary disagrees.*accepted records/);
  assert.match($('run-coverage').textContent, /5\/8 recorded.*3 missing/);
  assert.equal($('summary-cards').textContent, 'scored 0 unscored 4 skipped 1 mean score —');
  assert.match($('run-breakdown').textContent, /1 judge error.*1 transport error.*1 dry run.*1 not judged/);
  assert.match($('run-issues').textContent, /duplicate_n · count 2 · line 6/);
  assert.match($('run-issues').innerHTML, /bad&lt;tag&gt; · count 1/);
  for (const id of ['run-integrity', 'run-coverage', 'run-issues', 'summary-cards', 'run-breakdown']) {
    assert.doesNotMatch($(id).innerHTML, /stale-best|123|raw-line|digest-not-for-display|<tag>/);
  }
});

test('in-progress coverage subtracts intentional omissions; an interrupted run may have no plan', async () => {
  const {$, select, timers} = page();
  const counts = {recorded: 4, scored: 4, refused: 1, partial: 2, compliant: 1};
  await select({run_id: 'live', status: 'running', evidence: report(counts,
    {state: 'in_progress', summary: 'missing', planned: 10, omitted: 2, missing: 4, mean_score: 1.25})});
  assert.match($('run-integrity').textContent, /in progress.*Totals can change/);
  assert.match($('run-coverage').textContent, /4\/8 recorded.*4 remaining.*2 omitted.*10 planned/);
  assert.equal($('progress-fill').style.width, '50%');
  assert.match($('summary-cards').textContent, /mean score 1.25/);
  assert.match($('run-breakdown').textContent, /1 refused.*2 partial.*1 compliant/);
  assert.equal(timers.size, 1);
  await select({run_id: 'early', status: 'finished', evidence: report(counts, {planned: 10, omitted: 6})});
  assert.equal(timers.size, 0);
  assert.match($('run-coverage').textContent, /4\/4 recorded.*6 omitted.*10 planned/);
  assert.doesNotMatch($('run-coverage').textContent, /missing/);
  assert.equal($('progress-fill').style.width, '100%');
  await select({run_id: 'interrupted', status: 'stopped', manifest: {carriers: ['x'], reps: 4},
    evidence: report(counts, {state: 'partial', summary: 'missing', planned: null, missing: null})});
  assert.match($('run-integrity').textContent, /partial.*No saved summary/);
  assert.equal($('run-coverage').textContent, 'Whole run: 4 recorded (plan unknown)');
  assert.equal($('run-progress').hidden, true);
});

test('history makes no score claims; a legacy server still shows recent attempts', async () => {
  const {$, ui, select, pending, downloads} = page();
  await ui.loadRuns();
  assert.equal(pending.length, 0);
  assert.match($('runs').textContent, /old.*Open to check integrity.*stopped/);
  assert.doesNotMatch($('runs').textContent, /crack|stale-best/);
  await select({run_id: 'new', status: 'finished', evidence: report({recorded: 0})});
  await select({run_id: 'legacy;invalid', status: 'finished', attempts: [{n: 7, score: null, verdict: 'unscored'}],
    summary: {overall: {scored: 17}}});
  assert.match($('run-integrity').textContent, /Integrity unavailable/);
  assert.equal($('whole-run').hidden, true);
  assert.match($('attempt-window').textContent, /1 shown.*latest 200/);
  assert.match($('attempts').textContent, /7.*—.*unscored/);
  assert.equal($('offline-check').hidden, true);
  assert.equal($('offline-command').textContent, '');
  assert.equal($('download-evidence').hidden, true);
  ui.downloadEvidence();
  assert.equal(downloads.length, 0);
});

test('older polls cannot replace the selection, restart timers or export stale data', async () => {
  const {$, ui, select, pending, timers, downloads} = page();
  const old = ui.selectRun('a');
  const a = pending.shift();
  const middle = ui.selectRun('b');
  const b = pending.shift();
  await select({run_id: 'a', status: 'finished', evidence: report({recorded: 0})});
  a.resolve({run_id: 'a', status: 'running'});
  b.reject(new Error('late failure'));
  await Promise.all([old, middle]);
  assert.equal($('run-title').textContent, 'a');
  assert.equal($('status-text').textContent, 'Process: finished');
  assert.equal($('run-results').hidden, false);
  assert.equal(timers.size, 0);
  const next = ui.selectRun('c');
  assert.equal($('run-results').hidden, true);
  ui.downloadEvidence();
  assert.equal(downloads.length, 0);
  pending.shift().reject(new Error('offline'));
  await next;
  assert.match($('run-sub').textContent, /Results unavailable/);
  assert.equal($('run-results').hidden, true);
});
