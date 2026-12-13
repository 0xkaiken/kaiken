// The dashboard and the offline file reader use the same session index.
const Daybook = (() => {
  'use strict';

  const statuses = new Set([
    'running', 'paused', 'completed', 'error', 'failed', 'interrupted',
    'timed_out', 'idle_timeout', 'stopped', 'killed', 'aborted',
    'server_shutdown', 'verified', 'pending_verification', 'rejected',
  ]);
  const pad = n => String(n).padStart(2, '0');
  const localDay = date => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  const fold = text => text.toLowerCase().normalize('NFD').replace(/\p{M}/gu, '');
  const text = value => typeof value === 'string' ? value.trim().slice(0, 240) : '';

  function timestamp(value) {
    if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\d[T ]\d\d:\d\d/.test(value)) return null;
    const day = value.slice(0, 10);
    if (!Number.isFinite(Date.parse(day)) || new Date(day).toISOString().slice(0, 10) !== day) return null;
    const ms = Date.parse(value);
    return Number.isFinite(ms) ? ms : null;
  }

  function entry(record, live, preview) {
    const start = timestamp(record.start_time);
    const end = live ? null : timestamp(record.end_time);
    const duration = start !== null && end !== null && end >= start ? end - start : null;
    const status = text(record.status) || 'other';
    const date = start === null ? null : new Date(start);
    const title = text(record.title);
    const agent = text(record.agent);
    const kind = text(record.kind) || text(record.preset) || (record.mission_id ? 'Mission' : '');
    const runtime = text(record.runtime);
    const model = text(record.model);
    const snippet = typeof record.prompt === 'string' ? preview(record.prompt, 180) : '';
    const name = text(record.name) || title || agent || snippet || record.id;
    return {
      id: record.id, name, title, agent, kind, runtime, model, snippet, status, live, start, end, duration,
      elapsed: live && Number.isFinite(record.elapsed) && record.elapsed >= 0 ? record.elapsed * 1000 : null,
      lines: Number.isSafeInteger(record.log_lines_count) && record.log_lines_count >= 0 ? record.log_lines_count : null,
      day: date ? localDay(date) : '', hour: date ? date.getHours() : null,
      search: fold([record.id, name, title, agent, kind, engineName(runtime), model, snippet, status, stateName(status)].join('\n')),
    };
  }

  // Calendar presets use local boundaries. A night that crosses a clock change
  // need not be twelve hours long; only "Last 24 hours" is a fixed duration.
  function timeWindow(period, now) {
    if (period === '24h') return {since: now - 86400000};
    const start = new Date(now), end = new Date(now);
    if (period === 'night') {
      start.setDate(start.getDate() - 1);
      return {since: start.setHours(18, 0, 0, 0), until: end.setHours(6, 0, 0, 0)};
    }
    if (period === 'yesterday') {
      start.setDate(start.getDate() - 1);
      return {from: localDay(start), through: localDay(start)};
    }
    if (['1', '7', '30'].includes(period)) {
      start.setDate(start.getDate() - Number(period) + 1);
      return {from: localDay(start), through: localDay(end)};
    }
    return {};
  }

  function create(preview = value => text(value).replace(/\s+/g, ' ')) {
    let saved = [], rows = [];
    const valid = r => r && typeof r.id === 'string' && r.id.trim();
    return {
      update({active = [], history}) {
        // The server omits unchanged history. Don't rebuild the saved index
        // or retain full prompts when only the live counters changed.
        if (history !== undefined) {
          saved = history.filter(valid).map(row => entry(row, false, preview)).reverse();
        }
        const current = active.filter(valid).map(row => entry(row, true, preview));
        const ids = new Set(current.map(row => row.id));
        rows = current.concat(saved.filter(row => !ids.has(row.id)));
      },
      select({query = '', status, runtime, stars, order, period, now = Date.now(), ...dates} = {}) {
        // Unquoted terms may match different fields. A quoted phrase stays in one.
        const words = Array.from(fold(query).matchAll(/"([^"]+)"|(\S+)/g), m => m[1] || m[2]);
        const {from, through, since, until} = period ? timeWindow(period, now) : dates;
        const matches = rows.filter(row =>
          (!stars || stars.has(row.id)) &&
          (!status || (status === 'live' ? row.live : row.status === status)) &&
          (!runtime || row.runtime === runtime) &&
          (since === undefined || (row.start !== null && row.start >= since && row.start <= now)) &&
          (until === undefined || (row.start !== null && row.start < until)) &&
          (!from || row.day >= from) && (!through || (row.day && row.day <= through)) &&
          words.every(word => row.search.includes(word)));
        const key = order === 'longest' ? 'duration' : 'start';
        const direction = order === 'oldest' ? 1 : -1;
        return matches.sort((a, b) => {
          if (a.live !== b.live) return a.live ? -1 : 1;
          if (a[key] === null || b[key] === null) return Number(a[key] === null) - Number(b[key] === null);
          return direction * (a[key] - b[key]);
        });
      },
    };
  }

  // Only fixed category names and numbers belong in an export. An arbitrary
  // status, even on a well-formed record, may contain private text.
  function brief(rows, sample = false) {
    const counts = {};
    const edges = [];
    let live = 0, sessions = 0, total = 0;
    for (const row of rows) {
      const status = statuses.has(row.status) ? row.status : 'other';
      counts[status] = (counts[status] || 0) + 1;
      if (row.live) live++;
      if (row.duration === null) continue;
      sessions++;
      total += row.duration;
      if (row.duration) edges.push([row.start, 1], [row.start + row.duration, -1]);
    }
    // End before start at a shared instant: adjacent intervals never overlap.
    edges.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    let previous = 0, active = 0, peak = 0, occupied = 0, parallel = 0;
    for (const [time, delta] of edges) {
      if (active > 0) occupied += time - previous;
      if (active > 1) parallel += time - previous;
      active += delta;
      peak = Math.max(peak, active);
      previous = time;
    }
    return {
      format: 'kaiken-session-brief-v1', sample: sample === true, sessions: rows.length, live, statuses: counts,
      timing: {sessions, total_ms: total, occupied_ms: occupied, parallel_ms: parallel, peak},
    };
  }

  const dateLabel = new Intl.DateTimeFormat('en', {month: 'short', day: 'numeric', year: 'numeric'});
  const clock = new Intl.DateTimeFormat('en-GB', {hour: '2-digit', minute: '2-digit'});
  const stateName = status => status[0].toUpperCase() + status.slice(1).replaceAll('_', ' ');
  const count = (n, word) => `${n.toLocaleString('en')} ${word}${n === 1 ? '' : 's'}`;
  const engines = {claude: 'Claude Code', codex: 'Codex', opencode: 'OpenCode'};
  const engineName = runtime => Object.hasOwn(engines, runtime) ? engines[runtime] : runtime;

  function duration(ms) {
    if (ms === null) return 'Not recorded';
    const seconds = Math.floor(ms / 1000);
    const minutes = Math.floor(seconds / 60);
    if (minutes >= 60) return `${Math.floor(minutes / 60)}h` + (minutes % 60 ? ` ${minutes % 60}m` : '');
    if (minutes) return `${minutes}m` + (seconds % 60 ? ` ${seconds % 60}s` : '');
    return ms && !seconds ? '<1s' : `${seconds}s`;
  }

  function node(tag, cls, value) {
    const el = document.createElement(tag);
    el.className = cls;
    if (value !== undefined) el.textContent = value;
    return el;
  }

  function showDialog(dialog, title, explanation, facts) {
    dialog.querySelector('h2').textContent = title;
    dialog.querySelector('p').textContent = explanation;
    const list = dialog.querySelector('dl');
    list.replaceChildren();
    for (const [name, value] of facts) {
      if (value === '' || value === null) continue;
      list.append(node('dt', '', name), node('dd', '', value));
    }
    dialog.querySelector('.db-download').hidden = true;
    dialog.showModal();
  }

  function showBrief(dialog, report, offline) {
    const t = report.timing;
    const facts = [
      ['Sessions', report.sessions], ...(!offline ? [['Live in Command', report.live]] : []),
      ...Object.entries(report.statuses).map(([key, n]) => [stateName(key), n]),
      ['With start and end times', t.sessions],
    ];
    if (t.sessions) {
      facts.push(['Session time added up', duration(t.total_ms)],
        ['Time with any session open', duration(t.occupied_ms)],
        ['Time with at least two open', duration(t.parallel_ms)],
        ['Most open at once', t.peak]);
    }
    const note = (report.sample ? 'Sample data. ' : '') +
      'All matches count. Times cover full saved intervals, not CPU time. ' +
      'Live, incomplete and reversed intervals are excluded from timing.';
    showDialog(dialog, 'Session brief', note, facts);
    const area = dialog.querySelector('.db-download');
    area.hidden = false;
    function save(contents, ext, type) {
      const file = new Blob([contents], {type});
      const a = node('a', '');
      a.href = URL.createObjectURL(file);
      a.download = 'kaiken-session-brief.' + ext;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    }
    area.querySelector('.db-json').onclick = () =>
      save(JSON.stringify(report, null, 2) + '\n', 'json', 'application/json');
    area.querySelector('.db-md').onclick = () =>
      save(['# Kaiken session brief', '', note, '', ...facts.map(([key, value]) =>
        `- ${key}: ${value}`), ''].join('\n'), 'md', 'text/markdown');
  }

  function showRecord(dialog, row) {
    const when = ms => ms === null ? 'Not recorded' : `${dateLabel.format(ms)}, ${clock.format(ms)}`;
    showDialog(dialog, row.name, row.snippet || 'No request preview saved.', [
      ['Session ID', row.id], ['Status', stateName(row.status)],
      ['Started', when(row.start)], ['Ended', when(row.end)], ['Duration', duration(row.duration)],
      ['Engine', engineName(row.runtime)], ['Model', row.model], ['Kind', row.kind],
      ['Agent', row.agent], ['Title', row.title], ['Log lines', row.lines],
    ]);
  }

  function makeRow(open, star) {
    const item = node('div', 'db-row session-card');
    const pin = node('button', 'db-star');
    pin.type = 'button';
    const button = node('button', 'db-open');
    button.type = 'button';
    const time = node('span', 'db-time');
    const copy = node('span', 'db-copy');
    const name = node('strong', 'db-title');
    const snippet = node('span', 'db-snippet');
    const meta = node('span', 'db-meta');
    name.dir = snippet.dir = 'auto';
    copy.append(name, snippet, meta);
    const state = node('span', 'db-state');
    const label = node('span', '');
    const elapsed = node('span', 'db-duration');
    state.append(label, elapsed);
    button.append(time, copy, state);
    item.append(pin, button);
    let current;
    pin.onclick = () => star(current, pin);
    button.onclick = () => open(current);
    return {
      item, button,
      update(row, starred) {
        pin.setAttribute('aria-pressed', starred);
        if (row === current) return;
        current = row;
        pin.setAttribute('aria-label', `Star ${row.name}`);
        time.textContent = row.start === null ? 'No date' : clock.format(row.start);
        name.textContent = row.name;
        snippet.hidden = !row.snippet || row.snippet === row.name;
        snippet.textContent = snippet.hidden ? '' : row.snippet;
        const info = [row.kind, engineName(row.runtime), row.model, row.agent, row.title, row.id,
          row.lines !== null ? count(row.lines, 'line') : ''];
        meta.textContent = [...new Set(info.filter(part => part && part !== row.name))].join(' \u00b7 ');
        meta.hidden = !meta.textContent;
        label.className = statuses.has(row.status) ? `db-${row.status}` : '';
        label.textContent = stateName(row.status);
        const ms = row.duration ?? row.elapsed;
        elapsed.hidden = ms === null;
        elapsed.textContent = ms === null ? '' : duration(ms);
        button.title = [row.name, snippet.textContent, meta.textContent].filter(Boolean).join('\n');
      },
    };
  }

  function showRecent(host, rows, openLog) {
    const fragment = document.createDocumentFragment();
    for (const row of rows.slice(0, 3)) {
      const button = node('button', 'desk-entry');
      button.type = 'button';
      button.onclick = () => openLog(row.id, row.name);
      const title = node('strong', '', row.name);
      title.dir = 'auto';
      const start = row.start === null ? '' : `${dateLabel.format(row.start)}, ${clock.format(row.start)}`;
      const info = [start, engineName(row.runtime), row.duration !== null && duration(row.duration)];
      button.append(title, node('span', 'desk-entry-meta', info.filter(Boolean).join(' \u00b7 ')),
        node('span', 'desk-entry-status', stateName(row.status)));
      fragment.append(button);
    }
    host.replaceChildren(fragment);
  }

  function mount(host, {openLog, preview, recent} = {}) {
    const book = create(preview);
    const offline = !openLog;
    const storageKey = 'kaiken:daybook:stars';
    const pageSize = 30;
    let sample = false, stars = new Set(), hour = null, limit = pageSize;
    let all = [], results = [], snapshot;
    if (!offline) {
      try {
        const saved = JSON.parse(localStorage.getItem(storageKey));
        if (Array.isArray(saved)) stars = new Set(saved.filter(id => typeof id === 'string'));
      } catch { /* Storage is optional. */ }
    }
    host.classList.add('daybook');
    host.innerHTML = `
      <div class="db-notice" role="status">Loading sessions...</div>
      <div class="db-welcome" hidden>
        <h1>${offline ? 'This file has no sessions' : 'No sessions yet'}</h1>
        ${offline ? '<p>Open another sessions.json or go back to the sample.</p>' : `
          <p>Live sessions appear here as they start. You can search your last 100 saved sessions, star the ones to revisit and read their logs.</p>
          <a href="/daybook" target="_blank" rel="noopener">Explore a sample week &#8599;</a>
          <p>Opens in a new tab without starting an agent.</p>`}
      </div>
      <div class="db-index" hidden>
      <div class="db-overview">
        <div class="db-intro">
          <h1></h1>
          <p class="db-scope"></p>
          <button type="button" class="db-brief" disabled>Session brief <span aria-hidden="true">&#8599;</span></button>
        </div>
        <figure class="db-chart">
          <figcaption><span>Starts by local time</span> <span class="db-reading"></span></figcaption>
          <div class="db-bars" role="group" aria-label="Filter by start time"></div>
        </figure>
      </div>
      <dl class="db-activity" aria-label="Time across matching saved sessions" hidden>
        <div title="Time when at least one session was open, counting overlaps once">
          <dt>Wall time</dt><dd class="db-wall"></dd>
        </div>
        <div title="Time when at least two sessions were open">
          <dt>In parallel</dt><dd class="db-parallel"></dd>
        </div>
        <div title="Largest number of sessions open at the same time">
          <dt>Peak open</dt><dd class="db-peak"></dd>
        </div>
      </dl>
      <div class="db-filters" role="search" aria-label="Find sessions">
        <label class="db-search">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>
          </svg>
          <input type="search" autocomplete="off" placeholder="Search sessions" aria-label="Search sessions"
                 title="Search names, prompt previews and session details. Use double quotes for a phrase.">
        </label>
        <select class="db-range" data-native-select aria-label="Start date">
          <option value="">All dates</option><option value="1">Today</option>
          <option value="night">Last night</option><option value="yesterday">Yesterday</option>
          <option value="24h">Last 24 hours</option>
          <option value="7">Last 7 days</option><option value="30">Last 30 days</option>
          <option value="date">Pick a date</option><option value="range">Date range</option>
        </select>
        <select class="db-runtime" data-native-select aria-label="Engine"><option value="">All engines</option></select>
        <select class="db-status" data-native-select aria-label="Status"><option value="">All statuses</option></select>
        <button type="button" class="db-stars" aria-pressed="false">Starred</button>
        <div class="db-dates" hidden>
          <label><span>From</span><input type="date" class="db-from"></label>
          <label>Through<input type="date" class="db-through"></label>
        </div>
      </div>
      <p class="db-window" role="status"></p>
      <div class="db-list-head">
        <span class="db-count" role="status"></span>
        <button class="db-reset" type="button" hidden>Clear filters</button>
        <select class="db-order" data-native-select aria-label="Sort sessions">
          <option value="newest">Newest first</option>
          <option value="oldest">Oldest first</option>
          <option value="longest">Longest first</option>
        </select>
      </div>
      <div class="db-empty" id="history-empty" hidden></div>
      <div id="history-live"></div>
      <div id="history-ended"></div>
      <button class="db-more" type="button" hidden></button>
      <div class="db-foot"></div>
      </div>
      <dialog class="db-dialog" aria-labelledby="db-title">
        <form method="dialog"><button class="db-close" aria-label="Close">&times;</button></form>
        <h2 id="db-title"></h2>
        <p></p><dl></dl>
        <div class="db-download">
          <span>Counts and durations only. No names, IDs, prompts, dates or logs.</span>
          <button type="button" class="db-md">Download Markdown</button>
          <button type="button" class="db-json">Download JSON</button>
        </div>
      </dialog>`;
    const find = selector => host.querySelector(selector);
    const dialog = find('dialog');
    const welcome = find('.db-welcome'), index = find('.db-index');
    const search = find('input[type=search]');
    const range = find('.db-range'), dates = find('.db-dates');
    const start = find('.db-from'), end = find('.db-through');
    const windowNote = find('.db-window');
    const activity = find('.db-activity');
    const engine = find('.db-runtime'), status = find('.db-status');
    const order = find('.db-order'), starFilter = find('.db-stars');
    const foot = find('.db-foot');
    const reading = find('.db-reading');
    const chart = find('.db-chart');
    const empty = find('#history-empty');
    const more = find('.db-more');
    const reset = find('.db-reset');
    const scope = find('.db-scope');
    const listHead = find('.db-count');
    const report = find('.db-brief');
    const notice = find('.db-notice');
    let cards = new Map();
    const bars = [];
    const defaultFoot = offline
      ? 'Stars last until you load another file or close this tab.'
      : 'Stars save only session IDs in this browser. Live sessions appear first.';
    foot.textContent = defaultFoot;

    function open(row) {
      if (openLog) openLog(row.id, row.name);
      else showRecord(dialog, row);
    }

    function star(row, pin) {
      if (stars.has(row.id)) stars.delete(row.id);
      else stars.add(row.id);
      if (!offline) {
        try {
          localStorage.setItem(storageKey, JSON.stringify([...stars]));
        } catch {
          foot.textContent = 'Browser storage unavailable. Stars will last only in this tab.';
        }
      }
      pin.setAttribute('aria-pressed', stars.has(row.id));
      render();
      if (!pin.isConnected) starFilter.focus();
    }

    function describeBar(index) {
      reading.textContent = index === null ? '2-hour groups' : bars[index].title;
    }

    for (let i = 0; i < 12; i++) {
      const bar = node('button', 'db-bar');
      bar.type = 'button';
      bar.append(node('span', 'db-stick'), node('span', 'db-tick', pad(i * 2)));
      bar.onmouseenter = bar.onfocus = () => describeBar(i);
      bar.onmouseleave = bar.onblur = () => describeBar(hour);
      bar.onclick = () => {
        hour = hour === i ? null : i;
        filter();
      };
      bars.push(bar);
      find('.db-bars').append(bar);
    }

    function plot(rows) {
      const bins = Array(12).fill(0);
      for (const row of rows) if (row.hour !== null) bins[Math.floor(row.hour / 2)]++;
      const max = Math.max(1, ...bins);
      bars.forEach((bar, i) => {
        bar.style.setProperty('--height', `${100 * bins[i] / max}%`);
        bar.title = `${pad(i * 2)}:00 to ${pad(i * 2 + 2)}:00, ${count(bins[i], 'start')}`;
        bar.setAttribute('aria-label', bar.title);
        bar.setAttribute('aria-pressed', i === hour);
        bar.disabled = !bins[i] && i !== hour;
      });
      describeBar(hour);
      chart.classList.toggle('db-filtered', hour !== null);
    }

    function summarize(filtered) {
      snapshot = brief(results, sample);
      const t = snapshot.timing;
      const shown = Math.min(limit, results.length);
      const total = count(all.length, 'session');
      const label = shown < results.length ? `${shown} of ${results.length} shown` :
        filtered ? `${shown} ${shown === 1 ? 'match' : 'matches'}` : `${shown} shown`;
      const summary = t.sessions && t.sessions < results.length ? `${label} \u00b7 ${t.sessions} timed` : label;
      if (listHead.textContent !== summary) listHead.textContent = summary;
      find('.db-intro h1').textContent = count(results.length, 'session');
      scope.textContent = filtered ? `Filtered from ${total}` : !offline ? 'Live and up to 100 saved sessions' :
        sample ? 'A week of sample work' : 'From your file';
      activity.hidden = !all.some(row => row.duration !== null);
      find('.db-wall').textContent = t.sessions ? duration(t.occupied_ms) : 'N/A';
      find('.db-parallel').textContent = t.sessions ? duration(t.parallel_ms) : 'N/A';
      find('.db-peak').textContent = t.sessions ? t.peak : 'N/A';
    }

    // Key the visible page by session, not by the transient objects in a poll.
    // Leave buttons in place so counters can tick without dropping keyboard focus.
    function fillList(container, rows, next) {
      let slot = container.firstElementChild;
      function place(el) {
        if (el === slot) slot = slot.nextElementSibling;
        else container.insertBefore(el, slot);
      }
      let previous;
      for (const row of rows) {
        const group = row.live ? 'live' : row.day;
        if (group !== previous) {
          const heading = slot?.matches('h2') ? slot : node('h2', 'db-day');
          const title = row.live ? 'Live' : row.day ? dateLabel.format(row.start) : 'Date not recorded';
          if (heading.textContent !== title) heading.textContent = title;
          place(heading);
          previous = group;
        }
        const card = cards.get(row.id) || makeRow(open, star);
        card.update(row, stars.has(row.id));
        place(card.item);
        next.set(row.id, card);
      }
      while (slot) {
        const stale = slot;
        slot = slot.nextElementSibling;
        stale.remove();
      }
    }

    function render() {
      const query = search.value.trim();
      const starred = starFilter.getAttribute('aria-pressed') === 'true';
      const from = dates.hidden ? '' : start.value;
      const through = dates.hidden ? '' : range.value === 'date' ? from : end.value;
      const reversed = from && through && from > through;
      const invalid = !dates.hidden && (start.validity.badInput ||
        (range.value === 'date' ? !from : end.validity.badInput));
      const note = reversed ? 'Choose an end date on or after the start date.' :
        invalid ? 'Enter a complete date.' :
        range.value === 'night' ? 'Starts from 18:00 yesterday until 06:00 today, local time.' :
        range.value === 'range' ? 'Local start dates, inclusive. Leave either end open.' : '';
      if (note !== windowNote.textContent) windowNote.textContent = note;
      windowNote.classList.toggle('db-invalid', !!(reversed || invalid));
      const rows = reversed || invalid ? [] : book.select({query, from, through,
        period: dates.hidden ? range.value : '', stars: starred ? stars : null,
        status: status.value, runtime: engine.value, order: order.value});
      plot(rows);
      results = hour === null ? rows : rows.filter(row => row.hour !== null && Math.floor(row.hour / 2) === hour);
      reset.hidden = !(query || starred || range.value || status.value || engine.value || hour !== null);
      report.disabled = !results.length;
      summarize(!reset.hidden);
      empty.hidden = !!(results.length || reversed || invalid);
      empty.textContent = starred && !stars.size ? 'Star a session to keep it here.' : 'No sessions match these filters.';
      more.hidden = results.length <= limit;
      if (!more.hidden) more.textContent = `Show ${Math.min(pageSize, results.length - limit)} more sessions`;
      const page = results.slice(0, limit);
      const next = new Map();
      const focused = document.activeElement;
      fillList(find('#history-live'), page.filter(row => row.live), next);
      fillList(find('#history-ended'), page.filter(row => !row.live), next);
      cards = next;
      if (host.contains(focused) && document.activeElement !== focused) {
        focused.focus({preventScroll: true});
      }
    }

    function filter() {
      limit = pageSize;
      render();
    }

    function clear() {
      search.value = range.value = start.value = end.value = engine.value = status.value = '';
      dates.hidden = true;
      hour = null;
      starFilter.setAttribute('aria-pressed', 'false');
    }

    function options(select, values, label) {
      const wanted = new Set([...new Set(values.filter(Boolean))].sort());
      // Keep an explicitly chosen filter even if its last live match just ended.
      if (select.value) wanted.add(select.value);
      const current = [...select.options].slice(1);
      if (current.length === wanted.size && current.every(o => wanted.has(o.value))) return;
      const previous = select.value;
      select.length = 1;
      for (const value of wanted) select.add(new Option(label(value), value));
      select.value = previous;
    }

    search.oninput = filter;
    range.onchange = () => {
      const single = range.value === 'date';
      dates.hidden = !single && range.value !== 'range';
      if (!dates.hidden) {
        dates.querySelector('span').textContent = single ? 'Specific date' : 'From';
        end.parentElement.hidden = single;
        if (single && !start.value) start.value = localDay(new Date());
        start.focus();
      }
      filter();
    };
    start.oninput = end.oninput = engine.onchange = status.onchange = order.onchange = filter;
    starFilter.onclick = () => {
      starFilter.setAttribute('aria-pressed', starFilter.getAttribute('aria-pressed') !== 'true');
      filter();
    };
    reset.onclick = () => { clear(); filter(); search.focus(); };
    more.onclick = () => {
      const next = results[limit];
      limit += pageSize;
      render();
      cards.get(next.id)?.button.focus();
    };
    // The preview and downloads share one snapshot, even if a poll arrives.
    report.onclick = () => showBrief(dialog, snapshot, offline);
    dialog.addEventListener('click', event => {
      if (event.target === dialog && !dialog.matches(':hover')) dialog.close();
    });
    return {
      update(payload, isSample = false) {
        notice.hidden = true;
        if (offline) {
          sample = isSample;
          stars.clear();
          clear();
          order.value = 'newest';
          limit = pageSize;
        }
        book.update(payload);
        all = book.select();
        welcome.hidden = all.length > 0;
        index.hidden = !all.length;
        if (recent && !payload.active?.length) showRecent(recent, all, openLog);
        const states = all.map(row => row.status);
        if (!offline) states.push('live');
        options(status, states, stateName);
        options(engine, all.map(row => row.runtime), engineName);
        render();
      },
      refreshPeriod() {
        if (dates.hidden && range.value && host.offsetWidth) render();
      },
      unavailable() {
        notice.textContent = all.length ? 'Refresh failed. Showing the last snapshot.' :
          'Could not load sessions. Retrying automatically.';
        notice.hidden = false;
      },
      get hasSessions() { return all.length > 0; },
      focusSearch(view) {
        host.scrollTop = 0;
        if (!welcome.hidden) {
          welcome.querySelector('a')?.focus();
          return;
        }
        if (view === 'night' || view === 'starred') {
          clear();
          if (view === 'night') range.value = 'night';
          else starFilter.setAttribute('aria-pressed', 'true');
          filter();
        }
        search.focus();
        search.select();
      },
    };
  }

  return {create, brief, mount};
})();

if (typeof module !== 'undefined') module.exports = Daybook;
