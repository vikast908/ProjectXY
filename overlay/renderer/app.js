// Control panel — chat history (sessions sidebar) + configuration + controls.
// Owns its own WebSocket to the core (the core broadcasts to every client).


const $ = (id) => document.getElementById(id);
if (navigator.userAgent.includes('Electron')) document.body.classList.add('is-electron');

const ICONS = {
  copy: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
  check: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>',
  trash: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>',
  mic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 19v3"/></svg>',
  mute: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m2 2 20 20M9 9v3a3 3 0 0 0 5.12 2.12M15 9.34V5a3 3 0 0 0-5.94-.6M17 16.95A7 7 0 0 1 5 12v-2M19 10v2a7 7 0 0 1-.11 1.23M12 19v3"/></svg>',
};

let online = false;
let agentState = 'off';   // off | listening | active | paused
let listening = false;    // open-mic session on/off (from 'recording')
let speaking = false;     // TTS playing
let confirmId = null;
let curAssistant = null;
let saved = { model: '', vmodel: '' };   // last server-confirmed model values (for unsaved-edit UI)

// sessions
let sessionsList = [];     // [{id, title, last_ts, started_at, count}]
let activeId = null;       // the live conversation's session id (null = none yet)
let returning = false;
let viewing = null;        // if set, we're read-only viewing a PAST session id

const pending = new Map();
let noticeTimer, routeText = '', sending = false, previewId = null, previewTimer;
function notice(text) {
  clearTimeout(noticeTimer);
  $('notice').textContent = text;
  $('notice').classList.remove('hidden');
  noticeTimer = setTimeout(() => $('notice').classList.add('hidden'), 4500);
}
function send(o, onAck) {
  if (!online) { notice('Offline. Your changes have not been sent.'); return false; }
  const requestId = crypto.randomUUID();
  const timer = setTimeout(() => settle({ requestId, ok: false, error: 'No confirmation received. Check before retrying.' }), 15000);
  pending.set(requestId, { timer, onAck });
  window.overlay.command({ ...o, requestId });
  return true;
}
function settle(m) {
  const item = pending.get(m.requestId);
  if (item) {
    clearTimeout(item.timer);
    pending.delete(m.requestId);
    item.onAck?.(m.ok);
  }
  if (!m.ok) notice(m.error);
}
function connection(up) {
  online = up;
  $('conn').textContent = up ? 'online' : 'reconnecting';
  $('conn').className = 'conn ' + (up ? 'on' : 'off');
  document.body.classList.toggle('offline', !up);
  if (!up) {
    for (const requestId of pending.keys()) settle({ requestId, ok: false, error: 'Connection lost. Check before retrying.' });
    listening = speaking = false;
    agentState = 'off';
    if (confirmId != null || localConfirmCb) closeConfirm();
    closePreview();
  }
  updateUI();
}
function closePreview() {
  clearInterval(previewTimer);
  previewId = null;
  $('preview').classList.add('hidden');
  updateUI();
}
function preview(m) {
  if (previewId === m.id) return;
  previewId = m.id;
  $('preview').classList.remove('hidden');
  updateUI();
  const end = performance.now() + m.seconds * 1000;
  const draw = () => {
    $('preview-label').textContent = m.desc + ' · ' + Math.max(0, Math.ceil((end - performance.now()) / 1000)) + 's';
  };
  draw();
  previewTimer = setInterval(draw, 200);
  requestAnimationFrame(() => requestAnimationFrame(() => {
    if (!document.hidden && previewId === m.id) send({ type: 'preview_visible', id: m.id });
  }));
}
$('cancel-step').onclick = () => send({ type: 'cancel_action', id: previewId });
async function consent(m) {
  window.overlay.showApp();
  $('choose-local').classList.remove('hidden');
  const ok = await uiConfirm({ title: 'Choose speech recognition',
    question: 'OpenRouter receives captured speech for transcription before Jarvis checks the wake phrase. Local speech keeps audio on this PC. The brain may still receive text.',
    allowLabel: 'Use cloud speech', denyLabel: 'Cancel' });
  $('choose-local').classList.add('hidden');
  if (ok) send({ type: 'consent_cloud', model: m.model });
}
$('choose-local').onclick = () => {
  answerConfirm(false);
  send({ type: 'set_stt_device', value: 'auto' }, ok => {
    if (ok) send({ type: 'set_tts_backend', value: 'kokoro' }, saved => {
      if (saved) notice('Local speech selected. Press Listen when ready.');
    });
  });
};
function handle(m) {
  switch (m.type) {
    case 'connection': connection(m.online); break;
    case 'ack': settle(m); break;
    case 'notice': notice(m.text); break;
    case 'cloud_consent': consent(m); break;
    case 'decision_closed':
      if (confirmId === m.id) closeConfirm();
      if (previewId === m.id) closePreview();
      break;
    case 'state': agentState = m.state; updateUI(); break;
    case 'recording': listening = m.on; updateUI(); break;
    case 'speaking': speaking = m.on; updateUI(); break;
    case 'capabilities': renderCaps(m); break;
    case 'config': fillConfig(m); break;
    case 'sessions': sessionsList = m.list || []; activeId = (m.active ?? null); renderSessions(); break;
    case 'orb': $('orbdesign').value = m.value || 'plasma'; break;
    case 'orb_color': {
      const auto = (m.value === 'auto' || m.value == null);
      $('orbcolorhint').textContent = auto ? '· auto' : '· custom';
      if (!auto) $('orbcolor').value = hueToHex(Number(m.value));
      break;
    }
    case 'memory_state': $('memtoggle').checked = !!m.on; break;
    case 'memory': renderMemory(m); break;
    case 'history':                            // the live/current session's turns
      if (viewing !== null && !returning) break;
      if ('sessionId' in m) activeId = m.sessionId ?? null;
      returning = false; viewing = null; hideBanner(); renderTurns(m.turns || []);
      if (m.partial) appendAssistant(m.partial);
      renderSessions(); break;
    case 'session_detail':                     // a past session, read-only view
      viewing = m.id; renderTurns(m.turns || []); showBanner(); renderSessions();
      if ($('search').value.trim() && matches[m.id]) {
        const match = chat().querySelector('[data-turn="' + Number(matches[m.id].turn) + '"]');
        match?.scrollIntoView({ block: 'center' });
      }
      break;
    case 'transcript': addMsg(m.role, m.text); break;
    case 'assistant_delta': appendAssistant(m.text); break;
    case 'answer': finalizeAssistant(m.text); break;
    case 'action': if (m.status === 'preview') { preview(m); break; } addActivity(`${m.status}: ${m.desc}`, m.status, m.actionId); break;
    case 'confirm_request': onConfirm(m); break;
    case 'heard': showHeard(m); break;          // open-mic speech (incl. ignored/unaddressed)
    case 'search_results':                      // content hits for the sidebar search (FTS5)
      if (m.q === $('search').value.trim()) { contentHits = new Set(m.ids || []); matches = m.matches || {}; renderSessions(); }
      break;
    case 'ready': $('conn').textContent = 'ready'; break;
  }
}

// Transient toast for what the open mic heard but did NOT act on (attention gate) —
// keeps trust ("did it hear me?") without polluting the chat history.
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
// The toast stays in the DOM; .show drives opacity+transform (CSS owns enter/exit timing —
// the old display+opacity-in-one-frame pattern skipped the transition and snapped in).
let heardTimer = null;
function showToast(html, addressed) {
  const el = $('heardtoast');
  clearTimeout(heardTimer);
  el.classList.toggle('addressed', !!addressed);
  el.innerHTML = html;
  el.classList.add('show');
  heardTimer = setTimeout(() => el.classList.remove('show'), 3500);
}
function showHeard(m) {
  showToast(m.addressed
    ? `<span class="ht-ico">${ICONS.mic}</span><span>“${esc(m.text)}”</span>`
    : 'Waiting for “Jarvis”',
    m.addressed);
}

// ---- state → UI ----
function updateUI() {
  const pill = $('statepill');
  let label = 'Idle', cls = 'idle';
  if (speaking) { label = 'Speaking'; cls = 'speaking'; }
  else if (agentState === 'active') { label = 'Thinking'; cls = 'thinking'; }
  else if (listening) { label = 'Listening'; cls = 'listening'; }
  else if (agentState === 'paused') { label = 'Paused'; cls = 'paused'; }
  pill.textContent = online ? label : 'Offline';
  $('route').textContent = viewing !== null ? 'Read only · Resume to reply' : online ? (listening ? 'Mic on' : 'Mic off') + routeText : 'Offline · mic state unknown'; pill.className = 'statepill ' + cls;

  const lb = $('listen');
  $('listen-label').textContent = listening ? 'Listening' : 'Listen';
  lb.title = listening ? 'Stop the open mic' : 'Start the open mic';
  lb.classList.toggle('on', listening);

  $('interrupt').disabled = !(speaking || agentState === 'active' || previewId !== null || confirmId !== null);
  const showThinking = agentState === 'active' && !speaking && !curAssistant && viewing === null;
  $('thinkingbar').classList.toggle('hidden', !showThinking);
}

// ---- chat rendering ----
const chat = () => $('chat');
const scroll = () => { chat().scrollTop = chat().scrollHeight; };
// Stick-to-bottom, not scroll-hijack: capture BEFORE appending (appending grows scrollHeight,
// which would make an at-bottom reader look scrolled-up). A user reading an earlier answer
// mid-stream must not be yanked down on every delta.
const nearBottom = () => { const c = chat(); return c.scrollHeight - c.scrollTop - c.clientHeight < 48; };
function refreshEmpty() { $('empty').classList.toggle('hidden', chat().children.length > 0); }

// A message bubble = text span + a hover "copy" button (FR-12). curAssistant
// points at the SPAN so streamed deltas append without clobbering the button.
// noAnim marks bulk-rendered history so the entrance animation only ever means "new".
// ts (epoch seconds) becomes a hover tooltip — history carries the stored turn time,
// live messages their arrival time.
function makeMsg(role, text, noAnim, ts) {
  const d = document.createElement('div'); d.className = 'msg ' + role + (noAnim ? ' no-anim' : '');
  if (ts) d.title = fmtTime(ts);
  const s = document.createElement('span'); s.className = 'msg-text'; s.textContent = text;
  d.appendChild(s);
  const b = document.createElement('button'); b.className = 'copy'; b.title = 'Copy';
  b.setAttribute('aria-label', 'Copy message'); b.innerHTML = ICONS.copy;
  b.onclick = (ev) => {
    ev.stopPropagation();
    try { window.overlay.copyText(s.textContent); } catch { notice('Copy failed. Select the message text to copy it.'); return; }
    b.innerHTML = ICONS.check; b.classList.add('did');
    b.setAttribute('aria-label', 'Copied');
    clearTimeout(b.copyTimer);
    b.copyTimer = setTimeout(() => { b.innerHTML = ICONS.copy; b.classList.remove('did'); b.setAttribute('aria-label', 'Copy message'); }, 950);
  };
  d.appendChild(b);
  return { d, s };
}

// live message helpers — no-op while viewing a past session (that turn is still
// saved server-side to the live session; we just don't disturb the read-only view).
function addMsg(role, text) {
  if (viewing !== null) return;
  if (role === 'user') curAssistant = null;
  const stick = role === 'user' || nearBottom();   // your own send always follows to the bottom
  const { d, s } = makeMsg(role, text, false, Date.now() / 1000);
  chat().appendChild(d);
  if (role === 'assistant') { curAssistant = s; $('thinkingbar').classList.add('hidden'); }
  refreshEmpty(); if (stick) scroll(); else $('latest').classList.remove('hidden');
}
function appendAssistant(t) {
  if (viewing !== null) return;
  if (!curAssistant) addMsg('assistant', '');
  $('thinkingbar').classList.add('hidden');
  const stick = nearBottom();
  curAssistant.textContent += t;
  refreshEmpty(); if (stick) scroll(); else $('latest').classList.remove('hidden');
}
function finalizeAssistant(t) {
  if (viewing !== null) return;
  if (t && !curAssistant) addMsg('assistant', t);
  else if (t && curAssistant.textContent !== t) curAssistant.textContent = t;
  curAssistant = null;
}
function addSystem(text, kind) {
  if (viewing !== null) return;
  if (kind) { addActivity(text, kind); return; }   // action-status lines collapse into one block
  const stick = nearBottom();
  const d = document.createElement('div'); d.className = 'msg system'; d.textContent = text;
  chat().appendChild(d); refreshEmpty(); if (stick) scroll();
}
// Consecutive action lines ("running: …", "done: …") used to spam the chat one centered
// line each. They now collapse into ONE quiet pill — latest step + a count — that expands
// to the full step list on click. Any normal message ends the group; the next task starts a new one.
function addActivity(text, kind, actionId) {
  const stick = nearBottom();
  let g = chat().lastElementChild;
  if (!g || !g.classList.contains('activity')) {
    g = document.createElement('div'); g.className = 'activity';
    const line = document.createElement('button'); line.className = 'activity-line';
    line.title = 'Show all steps';
    const spin = document.createElement('span'); spin.className = 'aspin';
    const done = document.createElement('span'); done.className = 'adone'; done.textContent = '✓';
    const at = document.createElement('span'); at.className = 'atext';
    const ac = document.createElement('span'); ac.className = 'acount';
    line.append(spin, done, at, ac);
    line.setAttribute('aria-expanded', 'false');
    line.onclick = () => line.setAttribute('aria-expanded', String(g.classList.toggle('open')));
    const steps = document.createElement('div'); steps.className = 'activity-steps';
    g.append(line, steps);
    chat().appendChild(g);
  }
  const steps = g.querySelector('.activity-steps');
  const st = (actionId && [...steps.children].find(row => row.dataset.id === actionId)) || document.createElement('div');
  if (actionId) st.dataset.id = actionId;
  st.className = '';
  st.textContent = text;
  if (['error','failed','denied','unknown'].includes(kind)) st.className = 'st-error';
  else if (['done', 'completed', 'success'].includes(kind)) st.className = 'st-done';
  steps.appendChild(st);
  g.querySelector('.atext').textContent = text;
  const n = steps.children.length;
  g.querySelector('.acount').textContent = n > 1 ? `${n} steps` : '';
  // Terminal statuses stop the spinner and show an end icon. Include the Hermes/ACP
  // statuses ("completed"/"success"/"failed") — omitting them left the loader spinning
  // forever on Hermes turns. Errors get a red ✗; everything else a ✓.
  const FAIL = ['error', 'failed', 'denied', 'unknown'];
  const TERMINAL = ['done', 'stopped', 'canceled', 'cancelled', 'killed', 'completed', 'success', ...FAIL];
  g.classList.toggle('done', TERMINAL.includes(kind));
  g.classList.toggle('error', FAIL.includes(kind));
  g.querySelector('.adone').textContent = FAIL.includes(kind) ? '✗' : ['stopped','canceled','cancelled','killed'].includes(kind) ? '–' : '✓';
  refreshEmpty(); if (stick) scroll(); else $('latest').classList.remove('hidden');
}
function renderTurns(turns) {
  chat().innerHTML = ''; curAssistant = null;
  for (const t of turns) {
    const row = makeMsg(t.role, t.text, true, t.ts).d;
    row.dataset.turn = t.id;
    chat().appendChild(row);
  }   // bulk: no entrance replay
  refreshEmpty(); scroll();
}

// ---- sessions sidebar ----
function fmtTime(sec) {
  if (!sec) return '';
  const d = new Date(sec * 1000), now = new Date();
  const hm = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  if (d.toDateString() === now.toDateString()) return hm;
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (d.toDateString() === y.toDateString()) return 'Yesterday';
  const opts = d.getFullYear() === now.getFullYear()
    ? { month: 'short', day: 'numeric' }
    : { month: 'short', day: 'numeric', year: 'numeric' };
  return d.toLocaleDateString([], opts);
}
function dateBucket(sec) {
  if (!sec) return 'Older';
  const d = new Date(sec * 1000), now = new Date();
  const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const dayMs = 86400000;
  const t = d.getTime();
  if (t >= startToday) return 'Today';
  if (t >= startToday - dayMs) return 'Yesterday';
  if (t >= startToday - 7 * dayMs) return 'Previous 7 days';
  return 'Older';
}
function renderSessions() {
  const box = $('sessions');
  const prevScroll = box.scrollTop;
  const focused = document.activeElement;
  const focusedId = focused?.dataset?.sessionId ? Number(focused.dataset.sessionId) : null;
  box.innerHTML = '';
  const q = ($('search').value || '').toLowerCase().trim();
  // Title match is instant; contentHits arrives async from the core's FTS5 over all turns,
  // so searching finds the conversation where something was SAID, not just its title.
  const list = sessionsList.filter((s) => !q || (s.title || '').toLowerCase().includes(q)
                                             || contentHits.has(s.id));
  const shown = (viewing === null) ? activeId : viewing;   // which one is on screen now
  if (!list.length) {
    const e = document.createElement('div'); e.className = 'sessions-empty';
    e.textContent = q ? 'No matching conversations.' : 'No conversations yet.\nStart talking and they’ll appear here.';
    box.appendChild(e); return;
  }
  let lastBucket = null;
  for (const s of list) {
    const bucket = dateBucket(s.last_ts);
    if (bucket !== lastBucket) {
      lastBucket = bucket;
      const g = document.createElement('div'); g.className = 'sess-group'; g.textContent = bucket;
      box.appendChild(g);
    }
    const d = document.createElement('div');
    d.className = 'sess' + (s.id === shown ? ' active' : '');
    d.dataset.sessionId = s.id;
    d.tabIndex = 0;                                     // keyboard-operable (design §10.6)
    d.setAttribute('role', 'button');
    if (s.summary) d.title = s.summary;                 // dreaming summary as hover detail
    const t = document.createElement('div'); t.className = 'sess-title'; t.textContent = s.title; d.appendChild(t);
    const mt = document.createElement('div'); mt.className = 'sess-meta';
    mt.textContent = `${fmtTime(s.last_ts)} · ${s.count} msg`; d.appendChild(mt);
    if (q && matches[s.id]) mt.textContent = matches[s.id].snippet;
    const del = document.createElement('button'); del.className = 'sess-del'; del.innerHTML = ICONS.trash;
    del.title = 'Delete'; del.setAttribute('aria-label', 'Delete conversation');
    del.onclick = async (ev) => {
      ev.stopPropagation();
      if (await uiConfirm({ title: 'Delete conversation', danger: true,
                            question: `Delete “${s.title}” permanently? Learned memories and diagnostic records are kept separately.`,
                            allowLabel: 'Delete', denyLabel: 'Cancel' }))
        send({ type: 'delete_session', id: s.id }, ok => { if (ok && viewing === s.id) changeChat({ type: 'get_history' }); });
    };
    d.appendChild(del);
    d.onclick = () => openSession(s.id);
    d.onkeydown = (ev) => {
      if (ev.target !== d) return;
      if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); openSession(s.id); }
      else if (ev.key === 'Delete') { ev.preventDefault(); del.onclick(ev); }
    };
    box.appendChild(d);
  }
  box.scrollTop = prevScroll;
  if (focusedId !== null) {
    box.querySelector(`.sess[data-session-id="${focusedId}"]`)?.focus({ preventScroll: true });
  }
}
function openSession(id) {
  if (id === activeId) { changeChat({ type: 'get_history' }); }   // back to the live one
  else { send({ type: 'get_session', id }); }               // view a past one (read-only)
}
function showBanner() {
  $('viewbanner').classList.remove('hidden');
  $('typebox').disabled = $('sendbtn').disabled = $('listen').disabled = true;
  $('route').textContent = 'Read only · Resume to reply';
}
function hideBanner() {
  $('viewbanner').classList.add('hidden');
  $('typebox').disabled = $('sendbtn').disabled = $('listen').disabled = false;
  updateUI();
}

// ---- memory panel ----
function memRow(text, onDelete) {
  const d = document.createElement('div'); d.className = 'memitem';
  const s = document.createElement('span'); s.className = 'memtext'; s.textContent = text; d.appendChild(s);
  if (onDelete) {
    const x = document.createElement('button'); x.className = 'memdel'; x.innerHTML = ICONS.trash; x.title = 'Forget';
    x.setAttribute('aria-label', 'Forget');
    x.onclick = async () => {
      if (await uiConfirm({ title: 'Forget this memory?', question: text, danger: true,
                            allowLabel: 'Forget', denyLabel: 'Keep' })) onDelete();
    }; d.appendChild(x);
  }
  return d;
}
function fillMem(el, items, render, onDelete, empty) {
  el.innerHTML = '';
  if (!items || !items.length) { el.innerHTML = `<div class="memempty">${empty}</div>`; return; }
  for (const it of items) el.appendChild(memRow(render(it), onDelete ? () => onDelete(it) : null));
}
function memorySource(item) {
  return ' · ' + fmtTime(item.ts) + (item.source_session ? ' · Chat #' + item.source_session : '');
}
function renderMemory(m) {
  $('memtoggle').checked = !!m.on;
  if (!profileDirty && document.activeElement !== $('memprofile')) $('memprofile').value = m.profile || '';
  const c = m.counts || {};
  $('memcounts').textContent = `${c.facts || 0} facts · ${c.lessons || 0} lessons · ${c.sessions || 0} sessions`;
  fillMem($('memfacts'), m.facts, (f) => `[${f.kind}] ${f.text}${memorySource(f)}`,
          (f) => send({ type: 'delete_fact', id: f.id }), 'Nothing learned yet.');
  fillMem($('memlessons'), m.lessons, (l) => `When ${l.mistake} → ${l.correction}${memorySource(l)}`,
          (l) => send({ type: 'delete_lesson', id: l.id }), 'No lessons yet.');
  fillMem($('memskills'), m.skills, (s) => s.name, null, 'No skills.');
}

// ---- config / capabilities ----
// Model fields save on an explicit "Set" click, so surface unsaved edits: while
// the input differs from the last server-confirmed value, the Set button lights
// up as a live CTA; clicking it flashes "Saved ✓".
const setBtnFor = (key) => document.querySelector(`[data-set="${key}"]`);
const inputFor = (key) => (key === 'model' ? $('model') : $('vmodel'));
function refreshDirty(key) {
  const dirty = inputFor(key).value.trim() !== saved[key];
  inputFor(key).classList.toggle('dirty', dirty);
  setBtnFor(key).classList.toggle('dirty', dirty);
}
function fillConfig(m) {
  routeText = ' · ' + (m.stt_effective === 'cloud' ? 'Cloud input' : 'Local input') +
    ' · ' + (m.tts_backend === 'openrouter' ? 'Cloud output' : m.tts_backend === 'none' ? 'No voice' : 'Local output') +
    ' · Control ' + (m.actions ? 'on' : 'off');
  if (m.tts_preference) $('ttsbackend').value = m.tts_preference;
  updateUI();
  saved.model = m.model || '';
  saved.vmodel = m.vision_model || '';
  if (!$('model').classList.contains('dirty') && document.activeElement !== $('model')) $('model').value = saved.model;
  if (!$('vmodel').classList.contains('dirty') && document.activeElement !== $('vmodel')) $('vmodel').value = saved.vmodel;
  $('effort').value = m.effort || 'low';
  $('shadow').checked = !!m.shadow;
  $('actions').checked = !!m.actions;
  $('hermes').checked = !!m.hermes;
  // voice / speed / effect pickers (sync option lists when catalog/backend changes)
  if (m.voices) {
    const html = m.voices.map((v) => `<option value="${v[0]}">${v[1]}</option>`).join('');
    if ($('ttsvoice').innerHTML !== html) $('ttsvoice').innerHTML = html;
  }
  if (m.voice) $('ttsvoice').value = m.voice;
  if ($('ttshint')) {
    $('ttshint').textContent = m.tts_backend === 'openrouter'
      ? `— ${m.tts_model || 'fish-audio/s3-pro:free'}`
      : (m.tts_backend ? `— local (${m.tts_backend})` : '');
  }
  if (m.effects && $('ttseffect').options.length === 0)
    $('ttseffect').innerHTML = m.effects.map((e) => `<option value="${e[0]}">${e[1]}</option>`).join('');
  if (m.effect) $('ttseffect').value = m.effect;
  if (m.speed != null) $('ttsspeed').value = String(m.speed);
  // OCR compute device (GPU/CPU) + honest availability hint
  if (m.ocr_device) $('ocrdevice').value = m.ocr_device;
  if (m.ocr_effective !== undefined) {
    $('ocrhint').textContent = m.ocr_gpu
      ? `— running on ${String(m.ocr_effective).toUpperCase()}`
      : '— GPU unavailable, using CPU (install onnxruntime-gpu)';
  }
  // Speech-recognition backend/device + barge-in
  const cloudOpt = $('sttdevice').querySelector('option[value="cloud"]');
  if (cloudOpt && m.stt_model) cloudOpt.textContent = `OpenRouter (${m.stt_model})`;
  if (m.stt_effective === 'cloud') {
    $('sttdevice').value = 'cloud';
    $('stthint').textContent = '· cloud';
  } else {
    if (m.stt_device) $('sttdevice').value = m.stt_device;
    if (m.stt_effective !== undefined) {
      $('stthint').textContent = m.stt_gpu
        ? `— running on ${String(m.stt_effective).toUpperCase()}`
        : '— GPU unavailable, using CPU';
    }
  }
  if (m.barge_in !== undefined) $('bargein').checked = !!m.barge_in;
  if (m.attention) $('attention').value = m.attention;
  // Destructive-action permissions (allow = never ask; ask = confirm each)
  if (m.permissions) {
    $('permmode').value = m.permissions;
    $('permhint').textContent = m.permissions === 'ask'
      ? '— will confirm risky actions' : '— acts without asking';
  }
  // Orb color (auto = state-reactive default, else a fixed custom hue)
  if (m.orb_color !== undefined) {
    const auto = (m.orb_color === 'auto' || m.orb_color == null);
    $('orbcolorhint').textContent = auto ? '· auto' : '· custom';
    if (!auto) $('orbcolor').value = hueToHex(Number(m.orb_color));
  }
  refreshDirty('model'); refreshDirty('vmodel');
}
function toggleRow(id, show) { const e = document.getElementById(id); if (e) e.classList.toggle('hidden', !show); }
// hue(0-360) <-> hex, for the orb color picker (orb shaders are hue-driven)
function hueToHex(h) {                     // HSL(h, 0.9, 0.55) -> #rrggbb
  const s = 0.9, l = 0.55, a = s * Math.min(l, 1 - l);
  const ch = (n) => {
    const k = (n + h / 30) % 12;
    const x = l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1));
    return Math.round(255 * x).toString(16).padStart(2, '0');
  };
  return `#${ch(0)}${ch(8)}${ch(4)}`;
}
function hexToHue(hex) {
  const n = parseInt(hex.slice(1), 16), r = (n >> 16) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
  if (d === 0) return 0;
  let h; if (mx === r) h = ((g - b) / d) % 6; else if (mx === g) h = (b - r) / d + 2; else h = (r - g) / d + 4;
  return Math.round(((h * 60) + 360) % 360);
}
function renderCaps(m) {
  const items = [['mic', m.mic], ['stt', m.stt], ['voice', m.tts], ['brain', m.brain], ['vision', m.vision_helper]];
  if (m.hermes !== undefined) items.push(['hermes', m.hermes]);   // ACP session alive?
  // glyph + color (never color alone — design §10.6)
  $('caps').innerHTML = items.map(([k, v]) =>
    `<span class="cap ${v ? 'on' : 'off'}">${v ? '✓' : '○'} ${k}</span>`).join('');
}

// ---- confirm (one modal, two callers) ----
// Core-driven confirms (tool safety gate) and local UI confirms share the same in-app
// modal — native confirm() broke the app's visual identity at its most sensitive moments
// and blocked the renderer. Core confirms always win the slot.
let priorFocus = null, localConfirmCb = null;
function openConfirm({ title, question, danger, voiceHint, allowLabel, denyLabel }) {
  if (document.activeElement && !$('confirm').contains(document.activeElement))
    priorFocus = document.activeElement;
  $('confirm-q').textContent = question;
  $('confirm-title').textContent = title || (danger ? '⚠ Dangerous action' : 'Confirm action');
  $('confirm-allow').textContent = allowLabel || 'Allow';
  $('confirm-deny').textContent = denyLabel || 'Deny';
  $('confirm-hint').classList.toggle('hidden', !voiceHint);
  $('confirm').classList.toggle('danger', !!danger);
  $('confirm').classList.remove('hidden');
  for (const el of document.querySelectorAll('#topbar,#sidebar,#maincol > :not(#confirm):not(#notice)')) el.inert = true;
  $('confirm-deny').focus();                 // safe default focused (design §10.6)
}
function onConfirm(m) {                      // core-driven (tool gate)
  if (localConfirmCb) { const cb = localConfirmCb; localConfirmCb = null; cb(false); }
  $('choose-local').classList.add('hidden');
  confirmId = m.id;
  openConfirm({ question: m.question, danger: m.danger, voiceHint: listening });
  window.overlay.showApp();
}
function uiConfirm(opts) {                   // local (in-app) — replaces native confirm()
  return new Promise((resolve) => {
    if (confirmId != null || localConfirmCb) { resolve(false); return; }   // never fight a core confirm
    localConfirmCb = resolve;
    openConfirm(opts);
  });
}
// Minimal focus trap for the confirm modal: Tab cycles Deny⇄Allow, Escape = deny.
$('confirm').addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape') { ev.preventDefault(); answerConfirm(false); }
  else if (ev.key === 'Tab') {
    ev.preventDefault();
    const buttons = [...$('confirm').querySelectorAll('button:not(.hidden)')];
    buttons[(buttons.indexOf(document.activeElement) + (ev.shiftKey ? -1 : 1) + buttons.length) % buttons.length].focus();
  }
});
function answerConfirm(allow) {
  if (confirmId != null) { send({ type: 'confirm_response', id: confirmId, allow }); confirmId = null; }
  if (localConfirmCb) { const cb = localConfirmCb; localConfirmCb = null; cb(allow); }
  closeConfirm();
}
function closeConfirm() {
  confirmId = null;
  if (localConfirmCb) { localConfirmCb(false); localConfirmCb = null; }
  $('confirm').classList.add('hidden');
  for (const el of document.querySelectorAll('[inert]')) el.inert = false;
  if (priorFocus && priorFocus.isConnected) priorFocus.focus();
  else $('typebox').focus();
  priorFocus = null;
}

// ---- controls ----
// Typed input — same turn path as voice (core WS "text"; barge-in guarded there).
// Offline, the text STAYS in the box with a visible notice — never silently swallowed.
async function sendTyped() {
  const raw = $('typebox').value;
  const text = raw.trim();
  if (!text || sending || viewing !== null) return;
  if (agentState === 'active' && !await uiConfirm({ title: 'Task in progress',
      question: 'Stop the current task and send this message?', allowLabel: 'Stop and send', denyLabel: 'Keep working' })) return;
  sending = send({ type: 'text', text, sessionId: activeId }, ok => {
    sending = false;
    if (ok && $('typebox').value === raw) $('typebox').value = '';
  });
}
$('sendbtn').onclick = sendTyped;
$('typebox').onkeydown = ev => {
  if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); sendTyped(); }
};
$('latest').onclick = scroll;
chat().onscroll = () => $('latest').classList.toggle('hidden', nearBottom());
function changeChat(cmd) {
  returning = true;
  if (!send(cmd, () => { returning = false; })) returning = false;
}

$('listen').onclick = () => send({ type: 'listen_toggle' });   // Start/Stop listening (reflects state)
$('interrupt').onclick = () => send({ type: 'kill' });          // stop current speech/turn
$('newchat').onclick = () => changeChat({ type: 'clear_history' });   // "New chat" — starts a fresh session
$('newchattop').onclick = () => changeChat({ type: 'clear_history' });
$('sidetoggle').onclick = () => $('sidebar').classList.toggle('collapsed');
let wasCompact = window.innerWidth <= 800;
if (wasCompact) $('sidebar').classList.add('collapsed');
window.addEventListener('resize', () => {
  const compact = window.innerWidth <= 800;
  if (compact && !wasCompact) $('sidebar').classList.add('collapsed');
  wasCompact = compact;
});

// Full-page views (Settings / Memory) replace the chat — one open at a time, Esc closes.
function showPage(id) {
  if (id && window.innerWidth <= 800) $('sidebar').classList.add('collapsed');
  for (const p of ['settings', 'memory']) $(p).classList.toggle('hidden', p !== id);
  $('gear').classList.toggle('active', id === 'settings');
  $('membtn').classList.toggle('active', id === 'memory');
  if (id === 'memory') send({ type: 'get_memory' });
  if (!id) $('typebox').focus();
  else $(id + 'close').focus();          // back to chat → hands land in the composer
}
// Focus the composer whenever the panel surfaces with nothing else demanding focus —
// opening the panel almost always means "type something" (invisible-detail default).
function focusTypebox() {
  const busy = !$('settings').classList.contains('hidden') || !$('memory').classList.contains('hidden')
            || !$('confirm').classList.contains('hidden');
  if (!busy && (document.activeElement === document.body || document.activeElement === null))
    $('typebox').focus();
}
window.addEventListener('focus', focusTypebox);
$('gear').onclick = () => showPage($('settings').classList.contains('hidden') ? 'settings' : null);
$('settingsclose').onclick = () => showPage(null);
$('memoryclose').onclick = () => showPage(null);
document.addEventListener('keydown', (ev) => {
  if (!ev.defaultPrevented && ev.key === 'Escape' && $('confirm').classList.contains('hidden')) showPage(null);
});

// Empty-state suggestion chips — one click sends the example ask (same path as typing it).
document.querySelectorAll('.chip').forEach((c) => { c.onclick = () => { if (!$('typebox').value.trim()) { $('typebox').value = c.dataset.ask; sendTyped(); } else $('typebox').focus(); }; });
$('bg').onclick = () => window.overlay.hideOverlay();                       // run in background
$('off').onclick = () => window.overlay.turnOff();
$('orbdesign').onchange = () => send({ type: 'set_orb', value: $('orbdesign').value });   // switch orb style
$('orbcolor').onchange = () => send({ type: 'set_orb_color', value: hexToHue($('orbcolor').value) });
$('orbcolorreset').onclick = () => send({ type: 'set_orb_color', value: 'auto' });   // back to state-reactive default
let orbShown = true;
$('orbtoggle').onclick = () => { orbShown = !orbShown; window.overlay.setOrbVisible(orbShown); syncOrbBtn(); };
function syncOrbBtn() { $('orbtoggle').textContent = orbShown ? 'Hide orb' : 'Show orb'; }
window.overlay.onOrbVisible((v) => { orbShown = v; syncOrbBtn(); });        // stay in sync with tray/background
$('membtn').onclick = () => showPage($('memory').classList.contains('hidden') ? 'memory' : null);
$('memtoggle').onchange = () => send({ type: 'set_memory', on: $('memtoggle').checked });
let profileDirty = false;
$('memprofile').oninput = () => { profileDirty = true; };
$('memprofilesave').onclick = () => {
  const raw = $('memprofile').value;
  send({ type: 'set_profile', value: raw.trim() }, ok => {
    if (ok) {
      if ($('memprofile').value === raw) profileDirty = false;
      notice('Profile saved.');
    }
  });
};
$('ttsbackend').onchange = () => send({ type: 'set_tts_backend', value: $('ttsbackend').value });

// Settings section navigation (scrolls smoothly and tracks active rail item)
const settingsScroll = document.querySelector('#settings .page-scroll');
const settingsNav = [...document.querySelectorAll('.snav')];
function syncSettingsNav() {
  if (!settingsScroll || !settingsNav.length) return;
  let active = settingsNav[0].dataset.sec;
  if (settingsScroll.scrollTop + settingsScroll.clientHeight >= settingsScroll.scrollHeight - 8) {
    active = settingsNav[settingsNav.length - 1].dataset.sec;
  } else {
    const top = settingsScroll.getBoundingClientRect().top + 96;
    for (const btn of settingsNav) {
      const sec = document.getElementById(btn.dataset.sec);
      if (sec && sec.getBoundingClientRect().top <= top) active = btn.dataset.sec;
    }
  }
  for (const btn of settingsNav) btn.classList.toggle('active', btn.dataset.sec === active);
}
if (settingsScroll) settingsScroll.addEventListener('scroll', syncSettingsNav, { passive: true });
settingsNav.forEach((btn) => {
  btn.onclick = () => {
    settingsNav.forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    const sec = document.getElementById(btn.dataset.sec);
    if (sec) sec.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth', block: 'start' });
  };
});
// Search: filter titles locally right away, then ask the core for content matches (FTS5,
// debounced 250ms) and widen the list when they arrive.
let contentHits = new Set(), matches = {}, searchTimer = null;
function syncSearchClear() { $('searchclear').classList.toggle('hidden', !$('search').value.trim()); }
$('searchclear').onclick = () => {
  $('search').value = ''; contentHits = new Set(); syncSearchClear(); renderSessions(); $('search').focus();
};
$('search').oninput = () => {
  syncSearchClear();
  contentHits.clear(); matches = {};
  renderSessions();
  clearTimeout(searchTimer);
  const q = $('search').value.trim();
  if (!q) { contentHits = new Set(); renderSessions(); return; }
  searchTimer = setTimeout(() => send({ type: 'search_sessions', q }), 250);
};
$('resume').onclick = () => { if (viewing !== null) changeChat({ type: 'resume_session', id: viewing }); };
$('closeview').onclick = () => changeChat({ type: 'get_history' });
$('confirm-allow').onclick = () => answerConfirm(true);
$('confirm-deny').onclick = () => answerConfirm(false);
$('effort').onchange = () => send({ type: 'set_effort', value: $('effort').value });
$('shadow').onchange = () => send({ type: 'set_shadow', on: $('shadow').checked });
$('actions').onchange = async () => {
  // High-consequence toggle — confirm before granting mouse/keyboard/run control.
  // Checkbox stays OFF until the in-app confirm says yes (never trust-then-revert).
  if ($('actions').checked) {
    $('actions').checked = false;
    const ok = await uiConfirm({ title: 'Enable desktop control', danger: true,
      question: 'Jarvis will be able to move your mouse, type, and run commands on this computer.',
      allowLabel: 'Enable', denyLabel: 'Cancel' });
    if (!ok) return;
    $('actions').checked = true;
  }
  send({ type: 'set_actions', on: $('actions').checked });
};
$('hermes').onchange = () => send({ type: 'set_hermes', on: $('hermes').checked });
$('ttsvoice').onchange = () => send({ type: 'set_voice', value: $('ttsvoice').value });
$('ttsspeed').onchange = () => send({ type: 'set_speed', value: parseFloat($('ttsspeed').value) });
$('ttseffect').onchange = () => send({ type: 'set_effect', value: $('ttseffect').value });
$('ocrdevice').onchange = () => send({ type: 'set_ocr_device', value: $('ocrdevice').value });
$('permmode').onchange = () => send({ type: 'set_permissions', value: $('permmode').value });
$('sttdevice').onchange = () => send({ type: 'set_stt_device', value: $('sttdevice').value });
$('bargein').onchange = () => send({ type: 'set_barge', on: $('bargein').checked });
$('attention').onchange = () => send({ type: 'set_attention', value: $('attention').value });
$('model').oninput = () => refreshDirty('model');
$('vmodel').oninput = () => refreshDirty('vmodel');
document.querySelectorAll('[data-set]').forEach((b) => {
  b.onclick = () => {
    const key = b.dataset.set;
    const val = inputFor(key).value.trim();
    if (key === 'model' && !val) return notice('Enter a model name.');
    send({ type: key === 'model' ? 'set_model' : 'set_vision_model', value: val }, ok => {
      if (ok) { refreshDirty(key); notice('Applied until restart.'); }
    });
  };
});

window.overlay.subscribe(handle);
updateUI();
focusTypebox();
