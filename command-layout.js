// Navigate the existing Command panels without moving or rebuilding their contents.
window.CommandLayout = (() => {
  'use strict';

  const byId = id => document.getElementById(id);
  const app = byId('app');
  const panels = byId('desk-panels');
  const focus = byId('desk-focus');
  const menu = byId('desk-menu');
  const toggle = byId('desk-menu-button');
  const tabBar = document.querySelector('.tab-bar');
  const tabs = [...tabBar.querySelectorAll('.tab')];
  const dialog = byId('desk-switch');
  const search = dialog.querySelector('input');
  const results = byId('desk-results');

  function closeMenu() {
    toggle.setAttribute('aria-expanded', 'false');
  }

  toggle.onclick = () => toggle.setAttribute('aria-expanded', toggle.getAttribute('aria-expanded') !== 'true');
  document.addEventListener('click', event => {
    if (event.target === toggle || event.target.closest('.kselect-menu')) return;
    if (!menu.contains(event.target) || event.target.closest('a, .ui-pulse, #watchdog-btn, #auth-btn')) closeMenu();
  });
  document.addEventListener('focusin', event => {
    if (!event.target.closest('#desk-menu, #desk-menu-button, .kselect-menu')) closeMenu();
  });

  function focusWorkspace(enabled) {
    app.classList.toggle('desk-focused', enabled);
    focus.setAttribute('aria-pressed', enabled);
    focus.title = enabled ? 'Show panels' : 'Focus workspace';
    focus.setAttribute('aria-label', focus.title);
    const selected = document.querySelector('.tab.active');
    selected?.scrollIntoView({block: 'nearest', inline: 'nearest'});
  }
  focus.onclick = () => focusWorkspace(!app.classList.contains('desk-focused'));

  function show(pane) {
    closeMenu();
    if ((pane === 'left' || pane === 'right') && app.classList.contains('desk-focused')) focusWorkspace(false);
    app.dataset.pane = pane;
    for (const button of panels.children) {
      button.setAttribute('aria-pressed', button.getAttribute('aria-controls') === pane);
    }
  }
  for (const button of panels.children) {
    const pane = button.getAttribute('aria-controls');
    button.onclick = () => pane === 'bottom' ? setTerminalCollapsed(false) : show(pane);
  }

  function visit(tab) {
    switchTab(tab.dataset.tab);
    tab.focus({preventScroll: true});
  }

  function wireTab(tab, panel, index, group, activate) {
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', panel.id);
    panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', tab.id);
    tab.addEventListener('keydown', event => {
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      const to = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0,
        End: group.length - 1, Enter: index, ' ': index}[event.key];
      if (to === undefined) return;
      event.preventDefault();
      activate(group[(to + group.length) % group.length]);
    });
  }

  tabs.forEach((tab, index) => {
    tab.id ||= 'desk-tab-' + tab.dataset.tab;
    tab.setAttribute('aria-keyshortcuts', (index + 1) % 10);
    tab.querySelector('.tab-idx').setAttribute('aria-hidden', 'true');
    wireTab(tab, byId('tab-' + tab.dataset.tab), index, tabs, visit);
  });
  const dock = [...byId('right-dock-tabs').querySelectorAll('[role=tab]')];
  dock.forEach((tab, index) => {
    wireTab(tab, byId(tab.id.replace('rtab-', 'right-pane-')), index, dock, target => {
      switchRightTab(target.id.slice('rtab-'.length));
      target.focus();
    });
  });

  function updateTabEdges() {
    tabBar.classList.toggle('before', tabBar.scrollLeft > 1);
    tabBar.classList.toggle('after', tabBar.scrollWidth - tabBar.clientWidth - tabBar.scrollLeft > 1);
  }
  tabBar.addEventListener('scroll', updateTabEdges, {passive: true});
  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(() => {
      if (!tabBar.clientWidth) return;
      tabBar.querySelector('.active')?.scrollIntoView({block: 'nearest', inline: 'nearest'});
      updateTabEdges();
    }).observe(tabBar);
  }

  // Find works on rendered entries, including streamed Markdown. Never rewrite
  // their HTML: a live update may still own and extend the last entry.
  function wireLogFind() {
    const output = byId('terminal'), toggle = byId('log-find-toggle');
    const bar = byId('log-find'), input = bar.querySelector('input');
    const counter = bar.querySelector('[role=status]');
    const previous = byId('log-prev'), next = byId('log-next');
    const follow = byId('autoscroll-btn');
    let hits = [], current = null, matcher = null, resume = false, timer = null;

    function reveal(entry, scroll = true) {
      const match = matcher.exec(entry.textContent);
      if (!match || !output.clientWidth) return;
      // A phrase can span several Markdown nodes. Map the match offsets back
      // onto the original text without disrupting streaming or copy buttons.
      const range = new Range();
      const text = document.createTreeWalker(entry, NodeFilter.SHOW_TEXT);
      const end = match.index + match[0].length;
      let offset = 0;
      while (text.nextNode()) {
        const node = text.currentNode;
        if (match.index >= offset && match.index < offset + node.length) {
          range.setStart(node, match.index - offset);
        }
        if (end <= offset + node.length) {
          range.setEnd(node, end - offset);
          break;
        }
        offset += node.length;
      }
      CSS.highlights?.set('log-find', new Highlight(range));
      if (!scroll) return;
      entry.closest('.prompt-header.collapsed')?.querySelector('.ph-expand')?.click();
      const first = range.startContainer.parentElement;
      first.closest('details')?.setAttribute('open', '');
      // Long prompts and code blocks can scroll independently of the log.
      for (let pane = first; pane; pane = pane.parentElement) {
        if (pane.scrollHeight > pane.clientHeight || pane.scrollWidth > pane.clientWidth) {
          const rect = range.getBoundingClientRect(), box = pane.getBoundingClientRect();
          pane.scrollTop += rect.top - box.top + (rect.height - box.height) / 2;
          if (rect.left < box.left || rect.right > box.right) pane.scrollLeft += rect.left - box.left;
        }
        if (pane === output) break;
      }
    }

    function select(index, scroll = true) {
      current?.classList.remove('log-current');
      CSS.highlights?.delete('log-find');
      const i = hits.length ? (index + hits.length) % hits.length : -1;
      current = hits[i];
      previous.disabled = next.disabled = !current;
      counter.textContent = current ? `${i + 1} / ${hits.length}` : input.value.trim() ? 'No matches' : '';
      if (!current) return;
      current.classList.add('log-current');
      reveal(current, scroll);
    }
    function scan(reset = false) {
      const term = input.value.trim();
      matcher = term ? new RegExp(term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'iu') : null;
      hits = matcher ? [...output.querySelectorAll('.term-line, .ph-body')]
        .filter(el => matcher.test(el.textContent)) : [];
      const keep = reset ? -1 : hits.indexOf(current);
      select(Math.max(keep, 0), keep < 0);
    }
    const observer = new MutationObserver(() => {
      if (!input.value || timer !== null) return;
      timer = setTimeout(() => { timer = null; scan(); }, 150);
    });
    if (typeof ResizeObserver !== 'undefined') {
      new ResizeObserver(() => {
        if (current && current.isConnected) reveal(current);
      }).observe(output);
    }

    function open() {
      setTerminalCollapsed(false);
      if (bar.hidden) {
        bar.hidden = false;
        toggle.setAttribute('aria-expanded', 'true');
        resume = autoScroll;
        if (resume) toggleAutoscroll();
        follow.disabled = true;
        follow.title = 'Paused while finding entries';
        observer.observe(output, {childList: true, characterData: true, subtree: true});
        scan(true);
      }
      input.focus();
      input.select();
    }
    function close() {
      if (bar.hidden) return;
      observer.disconnect();
      clearTimeout(timer);
      timer = null;
      input.value = '';
      scan(true);
      bar.hidden = true;
      toggle.setAttribute('aria-expanded', 'false');
      follow.disabled = false;
      follow.title = '';
      if (resume) toggleAutoscroll();
      if (output.offsetWidth) output.focus({preventScroll: true});
    }
    toggle.onclick = () => bar.hidden ? open() : close();
    byId('log-close').onclick = close;
    byId('terminal-toggle-btn').addEventListener('click', close);
    previous.onclick = () => select(hits.indexOf(current) - 1);
    next.onclick = () => select(hits.indexOf(current) + 1);
    input.oninput = () => scan(true);
    bar.onkeydown = event => {
      event.stopPropagation();
      if (event.isComposing) return;
      if (event.key === 'Escape') close();
      else if (event.target === input && event.key === 'Enter') (event.shiftKey ? previous : next).click();
      else return;
      event.preventDefault();
    };
    output.addEventListener('keydown', event => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'f') {
        event.preventDefault();
        open();
      }
    });
    return open;
  }
  const findInLog = wireLogFind();

  // This list deliberately names navigation targets, never arbitrary page buttons.
  function destinations() {
    const views = tabs.map(tab => {
      const label = [...tab.childNodes].find(n => n.nodeType === Node.TEXT_NODE && n.textContent.trim());
      const history = tab.dataset.tab === 'history';
      return {
        name: label.textContent.trim() + (history ? ' / Daybook' : ''),
        detail: tab.getAttribute('aria-keyshortcuts'),
        keywords: tab.title + (history ? ' search history' : ''),
        go() {
          visit(tab);
          if (history && sessionJournal) sessionJournal.focusSearch();
        },
      };
    });
    if (sessionJournal?.hasSessions) {
      for (const [name, view] of [['Last night', 'night'], ['Starred sessions', 'starred']]) {
        views.push({name, detail: 'Daybook', go() {
          switchTab('history');
          sessionJournal.focusSearch(view);
        }});
      }
    }
    views.push(
      {name: 'Commander', detail: 'Chat', go() { show('left'); byId('basilisk-chat-input').focus(); }},
      {name: 'New mission', detail: 'Draft', go() { switchRightTab('launch'); byId('prompt-input').focus(); }},
      {name: 'Presets', detail: 'Missions', go() { switchRightTab('presets'); byId('preset-search').focus(); }},
      {name: 'Tools', detail: 'Missions', go() { switchRightTab('tools'); byId('rtab-tools').focus(); }},
      {name: 'Agent log', detail: 'Output', go() { setTerminalCollapsed(false); byId('terminal').focus(); }},
      {name: 'Find in log', detail: 'Loaded entries', go: findInLog},
      {name: 'File explorer', detail: 'Ctrl B', go: openFilesDrawer},
      {name: 'Guide', detail: 'F1', go: () => UIShell.open()},
    );
    if (focus.offsetWidth) views.push({name: focus.title, detail: 'Layout', go: () => focus.click()});
    return views;
  }

  let choices = [], matches = [], selected = 0;
  function highlight(index) {
    if (!matches.length) return;
    selected = (index + matches.length) % matches.length;
    const active = results.children[selected];
    for (const option of results.children) option.setAttribute('aria-selected', option === active);
    search.setAttribute('aria-activedescendant', active.id);
    active.scrollIntoView({block: 'nearest'});
  }

  function choose(index) {
    const match = matches[index];
    if (!match) return;
    dialog.close();
    match.go();
  }

  function filter() {
    const terms = search.value.toLowerCase().trim().split(/\s+/);
    matches = choices.filter(item => {
      const text = `${item.name} ${item.keywords || ''} ${item.detail}`.toLowerCase();
      return terms.every(word => text.includes(word));
    });
    results.replaceChildren();
    dialog.querySelector('p').hidden = Boolean(matches.length);
    search.removeAttribute('aria-activedescendant');
    matches.forEach((item, i) => {
      const option = document.createElement('div');
      option.setAttribute('role', 'option');
      option.id = `desk-choice-${i}`;
      const detail = document.createElement('span');
      detail.textContent = item.detail;
      option.append(item.name, detail);
      option.onclick = () => choose(i);
      results.append(option);
    });
    results.scrollTop = 0;
    highlight(0);
  }

  function openJump() {
    closeMenu();
    choices = destinations();
    search.value = '';
    dialog.showModal();
    filter();
    search.focus();
  }

  byId('desk-jump').onclick = openJump;
  dialog.querySelector('button').onclick = () => dialog.close();
  dialog.addEventListener('click', event => {
    if (event.target === dialog && !dialog.matches(':hover')) dialog.close();
  });
  search.oninput = filter;
  search.onkeydown = event => {
    if (event.isComposing || event.altKey || event.metaKey || event.ctrlKey) return;
    if (event.key === 'ArrowDown') highlight(selected + 1);
    else if (event.key === 'ArrowUp') highlight(selected - 1);
    else if (event.key === 'Enter') choose(selected);
    else return;
    event.preventDefault();
  };
  // Neither reviewing a brief nor using Jump should trigger global launch,
  // log or tab shortcuts. Native dialog Escape still works.
  for (const modal of document.querySelectorAll('#desk-switch, .db-dialog')) {
    modal.addEventListener('keydown', event => event.stopPropagation());
  }
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && toggle.getAttribute('aria-expanded') === 'true') {
      closeMenu();
      toggle.focus();
      event.preventDefault();
    }
    if (!event.altKey || event.ctrlKey || event.metaKey || (event.key.toLowerCase() !== 'k' && event.code !== 'KeyK') ||
        event.repeat || event.isComposing || document.body.classList.contains('ui-guide-open') ||
        app.inert || document.querySelector('#pliny-pair, dialog[open], .modal-overlay.visible, #mission-lightbox:not([hidden])')) return;
    event.preventDefault();
    if (byId('files-drawer').classList.contains('open')) closeFilesDrawer();
    openJump();
  }, true);

  return {show, get compact() { return panels.offsetWidth > 0; }};
})();
