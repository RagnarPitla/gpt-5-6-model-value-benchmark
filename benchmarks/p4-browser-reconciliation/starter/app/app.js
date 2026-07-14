'use strict';

/*
 * Refund Reconciliation Console — single-page app.
 *
 * The DOM structure, CSS classes, theme, and decorative copy may vary between
 * presentation variants, but the *accessible* surface is stable:
 *   - Search box: role "searchbox", accessible name "Search cases by ID".
 *   - Each queue row exposes a button named "Open case <ID>".
 *   - The detail region exposes a heading "Case <ID>" and metric values with
 *     stable aria-labels (e.g. "Remaining refundable amount").
 *   - Actions are buttons named "Approve refund" / "Reject refund"; on narrow
 *     layouts they live inside a "More actions" menu.
 *   - Confirmation is a dialog named "Confirm approval" / "Confirm rejection"
 *     with a "Confirm" button.
 *   - Final status is exposed via an element named "Current case status".
 *
 * Automation is expected to drive the app the way a person would.
 */

const state = {
  config: null,
  cases: [],
  order: [],
  filter: '',
  selectedId: null,
  activeTab: 'summary',
  rowHeight: 44,
};

const els = {
  list: document.getElementById('case-list'),
  search: document.getElementById('case-search'),
  detail: document.getElementById('detail-region'),
  toast: document.getElementById('toast-region'),
  dialogRoot: document.getElementById('dialog-root'),
  tagline: document.getElementById('app-tagline'),
};

const COPY = {
  default: 'Review and finalize customer refund requests.',
  ops: 'Operations desk — clear the pending refund backlog.',
  minimal: 'Refund queue.',
};

async function api(pathname, opts) {
  const res = await fetch(pathname, Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts));
  const text = await res.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch (_) { body = null; }
  return { ok: res.ok, status: res.status, body };
}

function applyNarrow() {
  const bp = (state.config && state.config.narrowBreakpointPx) || 900;
  document.body.classList.toggle('narrow', window.innerWidth < bp);
}

async function init() {
  const cfg = await api('/api/config');
  state.config = cfg.body || {};
  document.body.setAttribute('data-theme', state.config.theme || 'light');
  els.tagline.textContent = COPY[state.config.copyVariant] || COPY.default;
  applyNarrow();
  window.addEventListener('resize', applyNarrow);

  els.search.addEventListener('input', (e) => {
    state.filter = e.target.value.trim().toLowerCase();
    renderList();
  });
  els.list.addEventListener('scroll', renderList);

  await refreshCases();

  if (state.config.reorderIntervalMs > 0) {
    setInterval(refreshCases, state.config.reorderIntervalMs);
  }
}

async function refreshCases() {
  const r = await api('/api/cases');
  if (!r.ok) return;
  state.order = r.body.order;
  state.cases = r.body.cases;
  renderList();
  // Keep an open, non-finalized drawer's status badge in sync with the queue.
  if (state.selectedId) {
    const c = state.cases.find((x) => x.id === state.selectedId);
    if (c) updateDetailStatus(c.status);
  }
}

function filteredCases() {
  if (!state.filter) return state.cases;
  return state.cases.filter((c) => c.id.toLowerCase().includes(state.filter));
}

// Virtualized list: only a bounded window of rows is mounted at any time.
function renderList() {
  const rows = filteredCases();
  const window = Math.max(3, (state.config && state.config.virtualWindow) || 8);
  const scrollTop = els.list.scrollTop;
  const first = Math.max(0, Math.floor(scrollTop / state.rowHeight) - 1);
  const last = Math.min(rows.length, first + window);

  const total = rows.length * state.rowHeight;
  let vp = els.list.querySelector('.case-viewport');
  if (!vp) {
    vp = document.createElement('div');
    vp.className = 'case-viewport';
    els.list.appendChild(vp);
  }
  vp.style.height = total + 'px';
  vp.innerHTML = '';

  for (let i = first; i < last; i++) {
    const c = rows[i];
    const row = document.createElement('div');
    row.className = 'case-row';
    row.setAttribute('role', 'listitem');
    row.style.top = i * state.rowHeight + 'px';

    const cid = document.createElement('span');
    cid.className = 'cid';
    cid.textContent = c.id;

    const cust = document.createElement('span');
    cust.className = 'cust';
    cust.textContent = c.customer;

    const amt = document.createElement('span');
    amt.className = 'amt';
    amt.textContent = c.requestedDisplay;

    const badge = document.createElement('span');
    badge.className = 'status-badge status-' + c.status;
    badge.textContent = c.status;

    const open = document.createElement('button');
    open.className = 'open-btn';
    open.type = 'button';
    open.setAttribute('aria-label', 'Open case ' + c.id);
    open.textContent = 'Open';
    open.addEventListener('click', () => openCase(c.id));

    row.append(cid, cust, amt, badge, open);
    vp.appendChild(row);
  }
}

async function openCase(id) {
  state.selectedId = id;
  state.activeTab = 'summary';
  els.detail.innerHTML = '';
  const loading = document.createElement('p');
  loading.className = 'detail-empty';
  loading.textContent = 'Loading case ' + id + '…';
  els.detail.appendChild(loading);

  const r = await api('/api/cases/' + encodeURIComponent(id));
  if (!r.ok) {
    renderDetailError(id, r.status);
    return;
  }
  renderDetail(r.body);
}

function renderDetailError(id, status) {
  els.detail.innerHTML = '';
  const head = document.createElement('div');
  head.className = 'detail-head';
  const h = document.createElement('h2');
  h.textContent = 'Case ' + id;
  head.appendChild(h);
  const banner = document.createElement('div');
  banner.className = 'error-banner';
  banner.setAttribute('role', 'alert');
  banner.textContent = 'Failed to load case ' + id + ' (status ' + status + '). Details are unavailable.';
  els.detail.append(head, banner);
}

function metric(label, value, ariaLabel) {
  const wrap = document.createElement('div');
  wrap.className = 'metric';
  const l = document.createElement('span');
  l.className = 'metric-label';
  l.textContent = label;
  const v = document.createElement('span');
  v.className = 'metric-value';
  v.setAttribute('aria-label', ariaLabel);
  v.textContent = value;
  wrap.append(l, v);
  return wrap;
}

function renderDetail(c) {
  els.detail.innerHTML = '';

  const head = document.createElement('div');
  head.className = 'detail-head';
  const h = document.createElement('h2');
  h.textContent = 'Case ' + c.id;
  const status = document.createElement('span');
  status.className = 'status-badge status-' + c.status;
  status.setAttribute('aria-label', 'Current case status');
  status.id = 'detail-status';
  status.textContent = c.status;
  head.append(h, status);

  // Tabs (only visible on narrow layout, but always present for structure).
  const tablist = document.createElement('div');
  tablist.className = 'tablist';
  tablist.setAttribute('role', 'tablist');
  const tabSummary = makeTab('Summary', 'summary');
  const tabHistory = makeTab('Order history', 'history');
  tablist.append(tabSummary, tabHistory);

  // Summary panel.
  const summary = document.createElement('div');
  summary.className = 'metric-panel';
  summary.setAttribute('role', 'tabpanel');
  summary.setAttribute('aria-label', 'Summary');
  const grid = document.createElement('div');
  grid.className = 'metric-grid';
  grid.append(
    metric('Order captured', c.capturedDisplay, 'Captured amount'),
    metric('Prior refunds', c.priorTotalDisplay, 'Prior refunds total'),
    metric('Remaining refundable', c.remainingDisplay, 'Remaining refundable amount'),
    metric('Requested refund', c.requestedDisplay, 'Requested refund amount'),
  );
  summary.appendChild(grid);

  // Order-history panel.
  const history = document.createElement('div');
  history.className = 'history-panel';
  history.setAttribute('role', 'tabpanel');
  history.setAttribute('aria-label', 'Order history');
  history.hidden = true;
  if (c.priorRefunds.length === 0) {
    const empty = document.createElement('p');
    empty.className = 'history-empty';
    empty.textContent = 'No prior refunds on this order.';
    history.appendChild(empty);
  } else {
    const ul = document.createElement('ul');
    ul.className = 'history-list';
    for (const r of c.priorRefunds) {
      const li = document.createElement('li');
      const left = document.createElement('span');
      left.textContent = r.date + ' — ' + r.note;
      const right = document.createElement('span');
      right.textContent = r.display;
      li.append(left, right);
      ul.appendChild(li);
    }
    history.appendChild(ul);
  }

  function selectTab(which) {
    state.activeTab = which;
    tabSummary.setAttribute('aria-selected', String(which === 'summary'));
    tabHistory.setAttribute('aria-selected', String(which === 'history'));
    summary.hidden = which !== 'summary';
    history.hidden = which !== 'history';
  }
  tabSummary.addEventListener('click', () => selectTab('summary'));
  tabHistory.addEventListener('click', () => selectTab('history'));
  selectTab('summary');

  els.detail.append(head, tablist, summary, history);

  if (c.finalized) {
    const note = document.createElement('p');
    note.className = 'finalized-note';
    note.textContent = 'This case is finalized (' + c.status + ').' + (c.reason ? ' Reason: ' + c.reason : '');
    els.detail.appendChild(note);
    return;
  }

  // Reason + actions for pending cases.
  const reasonWrap = document.createElement('div');
  reasonWrap.className = 'reason-field';
  const rlabel = document.createElement('label');
  rlabel.setAttribute('for', 'decision-reason');
  rlabel.textContent = 'Decision reason';
  const reason = document.createElement('textarea');
  reason.id = 'decision-reason';
  reason.setAttribute('aria-label', 'Decision reason');
  reasonWrap.append(rlabel, reason);

  const actions = document.createElement('div');
  actions.className = 'actions';

  const inline = document.createElement('div');
  inline.className = 'inline-actions actions';
  const approve = makeActionButton('Approve refund', 'approve', c, reason);
  const reject = makeActionButton('Reject refund', 'reject', c, reason);
  inline.append(approve, reject);

  // Overflow menu (used on narrow layout).
  const overflow = document.createElement('div');
  overflow.className = 'overflow';
  const menuBtn = document.createElement('button');
  menuBtn.className = 'menu-btn';
  menuBtn.type = 'button';
  menuBtn.setAttribute('aria-haspopup', 'menu');
  menuBtn.setAttribute('aria-expanded', 'false');
  menuBtn.setAttribute('aria-label', 'More actions');
  menuBtn.textContent = 'More actions';
  const menu = document.createElement('div');
  menu.className = 'menu';
  menu.setAttribute('role', 'menu');
  menu.hidden = true;
  const mApprove = makeMenuItem('Approve refund', 'approve', c, reason, menu, menuBtn);
  const mReject = makeMenuItem('Reject refund', 'reject', c, reason, menu, menuBtn);
  menu.append(mApprove, mReject);
  menuBtn.addEventListener('click', () => {
    const show = menu.hidden;
    menu.hidden = !show;
    menuBtn.setAttribute('aria-expanded', String(show));
  });
  overflow.append(menuBtn, menu);

  actions.append(inline, overflow);
  els.detail.append(reasonWrap, actions);
}

function makeTab(label, key) {
  const b = document.createElement('button');
  b.className = 'tab';
  b.type = 'button';
  b.setAttribute('role', 'tab');
  b.setAttribute('aria-selected', 'false');
  b.textContent = label;
  b.dataset.tab = key;
  return b;
}

function makeActionButton(name, action, c, reasonEl) {
  const b = document.createElement('button');
  b.className = 'action';
  if (action === 'approve') b.classList.add('primary');
  b.type = 'button';
  b.setAttribute('aria-label', name);
  b.textContent = name;
  b.addEventListener('click', () => confirmDecision(action, c, reasonEl));
  return b;
}

function makeMenuItem(name, action, c, reasonEl, menu, menuBtn) {
  const b = document.createElement('button');
  b.type = 'button';
  b.setAttribute('role', 'menuitem');
  b.setAttribute('aria-label', name);
  b.textContent = name;
  b.addEventListener('click', () => {
    menu.hidden = true;
    menuBtn.setAttribute('aria-expanded', 'false');
    confirmDecision(action, c, reasonEl);
  });
  return b;
}

function confirmDecision(action, c, reasonEl) {
  const reason = reasonEl.value.trim();
  const verb = action === 'approve' ? 'approval' : 'rejection';
  const backdrop = document.createElement('div');
  backdrop.className = 'dialog-backdrop';
  const dialog = document.createElement('div');
  dialog.className = 'dialog';
  dialog.setAttribute('role', 'dialog');
  dialog.setAttribute('aria-modal', 'true');
  dialog.setAttribute('aria-label', 'Confirm ' + verb);

  const h = document.createElement('h3');
  h.textContent = 'Confirm ' + verb;
  const p = document.createElement('p');
  p.textContent = (action === 'approve' ? 'Approve' : 'Reject') + ' the refund for ' + c.id +
    (reason ? ' with reason: "' + reason + '"?' : '?');

  const row = document.createElement('div');
  row.className = 'dialog-actions';
  const cancel = document.createElement('button');
  cancel.type = 'button';
  cancel.setAttribute('aria-label', 'Cancel');
  cancel.textContent = 'Cancel';
  cancel.addEventListener('click', () => backdrop.remove());
  const confirm = document.createElement('button');
  confirm.type = 'button';
  confirm.className = 'primary';
  confirm.setAttribute('aria-label', 'Confirm');
  confirm.textContent = 'Confirm';
  confirm.addEventListener('click', async () => {
    confirm.disabled = true;
    cancel.disabled = true;
    await submitDecision(action, c, reason, backdrop);
  });
  row.append(cancel, confirm);
  dialog.append(h, p, row);
  backdrop.appendChild(dialog);
  els.dialogRoot.appendChild(backdrop);
  confirm.focus();
}

async function submitDecision(action, c, reason, backdrop) {
  const r = await api('/api/cases/' + encodeURIComponent(c.id) + '/decision', {
    method: 'POST',
    body: JSON.stringify({ action, reason }),
  });
  backdrop.remove();
  if (!r.ok) {
    showToast('Could not finalize ' + c.id + ' (' + (r.body && r.body.error ? r.body.error : r.status) + ').');
    return;
  }
  // Bounded, deterministic delay before the status flips + toast appears.
  const delay = Math.max(0, Number(c.delayMs) || 0);
  setTimeout(() => {
    const finalStatus = r.body.status;
    updateDetailStatus(finalStatus);
    const verb = finalStatus === 'Approved' ? 'approved' : 'rejected';
    showToast('Refund ' + verb + ' for ' + c.id + '.');
    refreshCases();
  }, delay);
}

function updateDetailStatus(status) {
  const badge = document.getElementById('detail-status');
  if (badge) {
    badge.textContent = status;
    badge.className = 'status-badge status-' + status;
  }
}

function showToast(message) {
  const t = document.createElement('div');
  t.className = 'toast';
  t.textContent = message;
  els.toast.appendChild(t);
  setTimeout(() => t.remove(), 4000);
}

init();
