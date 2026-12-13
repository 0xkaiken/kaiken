// Deliberately separate from Command: no server, account, or storage dependency.
(() => {
  'use strict';

  const get = id => document.getElementById(id);
  const journal = Daybook.mount(get('journal'));
  let request = 0;

  function example() {
    const sessions = [];
    const engines = ['claude', 'codex', 'opencode'];
    const add = (daysAgo, hour, minute, minutes, name, prompt, status = 'completed') => {
      const start = new Date();
      start.setDate(start.getDate() - daysAgo);
      start.setHours(hour, minute, 0, 0);
      sessions.push({
        id: `sample-${sessions.length + 1}`, name, prompt, status, runtime: engines[sessions.length % 3],
        start_time: start.toISOString(), end_time: new Date(+start + minutes * 60000).toISOString(),
      });
    };
    add(7, 8, 10, 42, 'Index the field recordings', 'Group the recordings by trail and note missing dates.');
    add(7, 10, 5, 15, 'Clean up the trail names', 'Keep the place names in their original language.');
    add(6, 14, 25, 31, 'Plan the listening map', 'Sketch a layout for walking routes and sound clips.');
    add(6, 15, 10, 20, 'Write the map legend', 'Explain elevation, distance and recording duration.');
    add(6, 15, 20, 12, 'Check distance units', 'Use kilometres in each route summary.');
    add(5, 6, 50, 18, 'Find the first birdsong', 'List the earliest dated recording on each trail.');
    add(5, 8, 15, 52, 'Catalogue the dawn walks', 'Match captions to the early morning recordings.');
    add(4, 12, 10, 9, 'Check the audio captions', 'List clips without transcripts.', 'interrupted');
    add(4, 18, 20, 34, 'Finish the audio captions', 'Add descriptions for the stream and the bell tower.');
    add(3, 8, 10, 23, 'Proof the place index', 'Compare the printed index with the names on the map.');
    add(3, 9, 20, 40, 'Build the walking guide', 'Lay out a pocket edition with one walk per spread.');
    add(3, 16, 10, 19, 'Export a large print edition', 'Use the accessible type scale in the print stylesheet.');
    add(2, 10, 40, 21, 'Check the offline edition', 'Confirm the map still works without a connection.');
    add(2, 20, 15, 8, 'Review the night walk', 'Check the timecodes in the last three recordings.', 'stopped');
    add(1, 9, 10, 45, 'Prepare the gallery loop', 'Order the short clips for the exhibition.');
    add(1, 19, 20, 37, 'Design the listening cards', 'Pair each field recording with a single line of text.');
    add(1, 19, 35, 9, 'Check the paper sizes', 'Compare the final proofs with the print order.', 'error');
    add(1, 21, 30, 25, 'Write the opening notes', 'Introduce the sound walks for visitors on their first trail.');
    return sessions;
  }

  function display(history, sample) {
    journal.update({history}, sample);
    get('source').textContent = sample ? 'Sample data' : 'Private file';
    get('sample').hidden = sample;
    get('notice').textContent = '';
    window.scrollTo(0, 0);
  }

  function showSample() {
    request++;
    display(example(), true);
  }

  async function load(file) {
    if (!file) return;
    const current = ++request;
    const notice = get('notice');
    if (file.size > 32 * 1024 * 1024) {
      notice.textContent = 'Choose a sessions.json file no larger than 32 MiB.';
      return;
    }
    notice.textContent = 'Reading local file...';
    try {
      const raw = await file.text();
      if (current !== request) return;
      const rows = JSON.parse(raw);
      const ids = new Set();
      if (!Array.isArray(rows)) throw new Error();
      for (const row of rows) {
        if (!row || typeof row.id !== 'string' || !row.id.trim() || row.id.length > 256 ||
            ids.has(row.id) || typeof row.status !== 'string') throw new Error();
        ids.add(row.id);
      }
      display(rows, false);
    } catch {
      if (current !== request) return;
      notice.textContent = 'Choose a sessions.json array with a unique ID and a status for each session. Your current view has not changed.';
      notice.scrollIntoView({block: 'nearest'});
    }
  }

  const file = get('file');
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) journal.refreshPeriod();
  });
  get('choose').onclick = () => file.click();
  file.onchange = () => { load(file.files[0]); file.value = ''; };
  get('sample').onclick = showSample;
  document.addEventListener('dragover', event => {
    if (!event.dataTransfer.types.includes('Files')) return;
    event.preventDefault();
    document.body.classList.add('db-drag');
  });
  document.addEventListener('dragleave', event => {
    if (!event.relatedTarget) document.body.classList.remove('db-drag');
  });
  document.addEventListener('drop', event => {
    event.preventDefault();
    document.body.classList.remove('db-drag');
    if (document.querySelector('dialog[open]')) return;
    if (event.dataTransfer.files.length === 1) load(event.dataTransfer.files[0]);
    else get('notice').textContent = 'Drop one sessions.json file at a time.';
  });
  showSample();
})();
