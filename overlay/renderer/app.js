// Control panel — chat history (sessions sidebar) + configuration + controls.
// Owns its own WebSocket to the core (the core broadcasts to every client).

const WS_URL = 'ws://127.0.0.1:8765';
const $ = (id) => document.getElementById(id);

let ws = null;
let agentState = 'off';   // off | listening | active | paused
let listening = false;    // open-mic session on/off (from 'recording')
let speaking = false;     // TTS playing
let confirmId = null;
let curAssistant = null;
let saved = { model: '', vmodel: '' };   // last server-confirmed model values (for unsaved-edit UI)

// sessions
let sessionsList = [];     // [{id, title, last_ts, started_at, count}]
let activeId = null;       // the live conversation's session id (null = none yet)
let viewing = null;        // if set, we're read-only viewing a PAST session id

// ---- websocket ----
function connect() {
  ws = new WebSocket(WS_URL);
  ws.onopen = () => {
    $('conn').textContent = 'online'; $('conn').className = 'conn on';
    send({ type: 'get_history' });          // belt-and-suspenders: don't rely on connect race
    send({ type: 'get_config' });
    send({ type: 'list_sessions' });
  };
  ws.onclose = () => { $('conn').textContent = 'offline'; $('conn').className = 'conn off'; setTimeout(connect, 1000); };
  ws.onmessage = (e) => handle(JSON.parse(e.data));
}
function send(o) { if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(o)); }

function handle(m) {
  switch (m.type) {
    case 'state': agentState = m.state; updateUI(); break;
    case 'recording': listening = m.on; updateUI(); break;
    case 'speaking': speaking = m.on; updateUI(); break;
    case 'capabilities': renderCaps(m); break;
    case 'config': fillConfig(m); break;
    case 'sessions': sessionsList = m.list || []; activeId = (m.active ?? null); renderSessions(); break;
    case 'orb': $('orbdesign').value = m.value || 'plasma'; break;
    case 'orb_color': {
      const auto = (m.value === 'auto' || m.value == null);
      $('orbcolorhint').textContent = auto ? '(auto — reactive)' : '(custom)';
      if (!auto) $('orbcolor').value = hueToHex(Number(m.value));
      break;
    }
    case 'memory_state': $('memtoggle').checked = !!m.on; break;
    case 'memory': renderMemory(m); break;
    case 'history':                            // the live/current session's turns
      viewing = null; hideBanner(); renderTurns(m.turns || []); renderSessions(); break;
    case 'session_detail':                     // a past session, read-only view
      viewing = m.id; renderTurns(m.turns || []); showBanner(); renderSessions(); break;
    case 'transcript': addMsg(m.role, m.text); break;
    case 'assistant_delta': appendAssistant(m.text); break;
    case 'answer': finalizeAssistant(m.text); break;
    case 'action': addSystem(`${m.status}: ${m.desc}`, m.status); break;
    case 'confirm_request': onConfirm(m); break;
    case 'heard': showHeard(m); break;          // open-mic speech (incl. ignored/unaddressed)
    case 'ready': addSystem('ready — models warmed', 'done'); break;
  }
}

// Transient toast for what the open mic heard but did NOT act on (attention gate) —
// keeps trust ("did it hear me?") without polluting the chat history.
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
let heardTimer = null, heardHideTimer = null;
function showHeard(m) {
  const el = $('heardtoast');
  clearTimeout(heardTimer); clearTimeout(heardHideTimer);
  el.hidden = false;
  el.classList.toggle('addressed', !!m.addressed);
  el.innerHTML = m.addressed
    ? `<span class="ht-ico">🎙</span><span>“${esc(m.text)}”</span>`
    : `<span class="ht-ico">🔇</span><span>heard — say <b>“Jarvis”</b> to talk to me: “${esc(m.text)}”</span>`;
  el.style.opacity = '1';
  heardTimer = setTimeout(() => {
    el.style.opacity = '0';
    heardHideTimer = setTimeout(() => { el.hidden = true; }, 450);
  }, 3500);
}

// ---- state → UI ----
function updateUI() {
  const pill = $('statepill');
  let label = 'Idle', cls = 'idle';
  if (speaking) { label = 'Speaking'; cls = 'speaking'; }
  else if (agentState === 'active') { label = 'Thinking'; cls = 'thinking'; }
  else if (listening) { label = 'Listening'; cls = 'listening'; }
  else if (agentState === 'paused') { label = 'Paused'; cls = 'paused'; }
  pill.textContent = label; pill.className = 'statepill ' + cls;

  const lb = $('listen');
  $('listen-label').textContent = listening ? 'Listening' : 'Listen';
  lb.title = listening ? 'Stop the open mic' : 'Start the open mic';
  lb.classList.toggle('on', listening);

  $('interrupt').disabled = !(speaking || agentState === 'active');
}

// ---- chat rendering ----
const chat = () => $('chat');
const scroll = () => { chat().scrollTop = chat().scrollHeight; };
function refreshEmpty() { $('empty').classList.toggle('hidden', chat().children.length > 0); }

// A message bubble = text span + a hover "copy" button (FR-12). curAssistant
// points at the SPAN so streamed deltas append without clobbering the button.
function makeMsg(role, text) {
  const d = document.createElement('div'); d.className = 'msg ' + role;
  const s = document.createElement('span'); s.className = 'msg-text'; s.textContent = text;
  d.appendChild(s);
  const b = document.createElement('button'); b.className = 'copy'; b.title = 'Copy'; b.textContent = '⧉';
  b.onclick = (ev) => {
    ev.stopPropagation();
    window.overlay.copyText(s.textContent);
    b.textContent = '✓'; b.classList.add('did');
    setTimeout(() => { b.textContent = '⧉'; b.classList.remove('did'); }, 900);
  };
  d.appendChild(b);
  return { d, s };
}

// live message helpers — no-op while viewing a past session (that turn is still
// saved server-side to the live session; we just don't disturb the read-only view).
function addMsg(role, text) {
  if (viewing !== null) return;
  if (role === 'user') curAssistant = null;
  const { d, s } = makeMsg(role, text);
  chat().appendChild(d);
  if (role === 'assistant') curAssistant = s;
  refreshEmpty(); scroll();
}
function appendAssistant(t) { if (viewing !== null) return; if (!curAssistant) addMsg('assistant', ''); curAssistant.textContent += t; refreshEmpty(); scroll(); }
function finalizeAssistant(t) { if (viewing !== null) return; if (curAssistant && !curAssistant.textContent.trim() && t) curAssistant.textContent = t; curAssistant = null; }
function addSystem(text, kind) {
  if (viewing !== null) return;
  if (kind) { addActivity(text, kind); return; }   // action-status lines collapse into one block
  const d = document.createElement('div'); d.className = 'msg system'; d.textContent = text;
  chat().appendChild(d); refreshEmpty(); scroll();
}
// Consecutive action lines ("running: …", "done: …") used to spam the chat one centered
// line each. They now collapse into ONE quiet pill — latest step + a count — that expands
// to the full step list on click. Any normal message ends the group; the next task starts a new one.
function addActivity(text, kind) {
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
    line.onclick = () => g.classList.toggle('open');
    const steps = document.createElement('div'); steps.className = 'activity-steps';
    g.append(line, steps);
    chat().appendChild(g);
  }
  const steps = g.querySelector('.activity-steps');
  const st = document.createElement('div'); st.textContent = text;
  if (kind === 'error') st.className = 'st-error';
  else if (kind === 'done') st.className = 'st-done';
  steps.appendChild(st);
  g.querySelector('.atext').textContent = text;
  const n = steps.children.length;
  g.querySelector('.acount').textContent = n > 1 ? `${n} steps` : '';
  g.classList.toggle('done', ['done', 'stopped', 'canceled', 'killed', 'error'].includes(kind));
  g.classList.toggle('error', kind === 'error');
  refreshEmpty(); scroll();
}
function renderTurns(turns) {
  chat().innerHTML = ''; curAssistant = null;
  for (const t of turns) chat().appendChild(makeMsg(t.role, t.text).d);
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
function renderSessions() {
  const box = $('sessions'); box.innerHTML = '';
  const q = ($('search').value || '').toLowerCase().trim();
  const list = sessionsList.filter((s) => !q || (s.title || '').toLowerCase().includes(q));
  const shown = (viewing === null) ? activeId : viewing;   // which one is on screen now
  if (!list.length) {
    const e = document.createElement('div'); e.className = 'sessions-empty';
    e.textContent = q ? 'No matches.' : 'No conversations yet.\nStart talking and they’ll appear here.';
    box.appendChild(e); return;
  }
  for (const s of list) {
    const d = document.createElement('div');
    d.className = 'sess' + (s.id === shown ? ' active' : '');
    d.tabIndex = 0;                                     // keyboard-operable (design §10.6)
    d.setAttribute('role', 'button');
    if (s.summary) d.title = s.summary;                 // dreaming summary as hover detail
    const t = document.createElement('div'); t.className = 'sess-title'; t.textContent = s.title; d.appendChild(t);
    const mt = document.createElement('div'); mt.className = 'sess-meta';
    mt.textContent = `${fmtTime(s.last_ts)} · ${s.count} msg`; d.appendChild(mt);
    const del = document.createElement('button'); del.className = 'sess-del'; del.textContent = '✕';
    del.title = 'Delete'; del.setAttribute('aria-label', 'Delete conversation');
    del.onclick = (ev) => { ev.stopPropagation(); if (confirm('Delete this conversation permanently?')) send({ type: 'delete_session', id: s.id }); };
    d.appendChild(del);
    d.onclick = () => openSession(s.id);
    d.onkeydown = (ev) => {
      if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); openSession(s.id); }
      else if (ev.key === 'Delete') { ev.preventDefault(); del.onclick(ev); }
    };
    box.appendChild(d);
  }
}
function openSession(id) {
  if (id === activeId) { send({ type: 'get_history' }); }   // back to the live one
  else { send({ type: 'get_session', id }); }               // view a past one (read-only)
}
function showBanner() { $('viewbanner').classList.remove('hidden'); }
function hideBanner() { $('viewbanner').classList.add('hidden'); }

// ---- memory panel ----
function memRow(text, onDelete) {
  const d = document.createElement('div'); d.className = 'memitem';
  const s = document.createElement('span'); s.className = 'memtext'; s.textContent = text; d.appendChild(s);
  if (onDelete) {
    const x = document.createElement('button'); x.className = 'memdel'; x.textContent = '✕'; x.title = 'Forget';
    x.onclick = onDelete; d.appendChild(x);
  }
  return d;
}
function fillMem(el, items, render, onDelete, empty) {
  el.innerHTML = '';
  if (!items || !items.length) { el.innerHTML = `<div class="memempty">${empty}</div>`; return; }
  for (const it of items) el.appendChild(memRow(render(it), onDelete ? () => onDelete(it) : null));
}
function renderMemory(m) {
  $('memtoggle').checked = !!m.on;
  if (document.activeElement !== $('memprofile')) $('memprofile').value = m.profile || '';
  const c = m.counts || {};
  $('memcounts').textContent = `${c.facts || 0} facts · ${c.lessons || 0} lessons · ${c.sessions || 0} sessions`;
  fillMem($('memfacts'), m.facts, (f) => `[${f.kind}] ${f.text}`,
          (f) => send({ type: 'delete_fact', id: f.id }), 'Nothing learned yet.');
  fillMem($('memlessons'), m.lessons, (l) => `When ${l.mistake} → ${l.correction}`,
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
function flashSaved(key) {
  const b = setBtnFor(key); b.classList.remove('dirty'); b.classList.add('saved');
  const prev = b.textContent; b.textContent = 'Saved ✓';
  setTimeout(() => { b.textContent = prev; b.classList.remove('saved'); }, 1200);
}
function fillConfig(m) {
  saved.model = m.model || '';
  saved.vmodel = m.vision_model || '';
  if (document.activeElement !== $('model')) $('model').value = saved.model;
  if (document.activeElement !== $('vmodel')) $('vmodel').value = saved.vmodel;
  $('effort').value = m.effort || 'low';
  $('shadow').checked = !!m.shadow;
  $('actions').checked = !!m.actions;
  $('hermes').checked = !!m.hermes;
  // voice / speed / effect pickers (populate option lists once from the catalogs)
  if (m.voices && $('ttsvoice').options.length === 0)
    $('ttsvoice').innerHTML = m.voices.map((v) => `<option value="${v[0]}">${v[1]}</option>`).join('');
  if (m.voice) $('ttsvoice').value = m.voice;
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
  // Speech-recognition device + barge-in
  if (m.stt_device) $('sttdevice').value = m.stt_device;
  if (m.stt_effective !== undefined) {
    $('stthint').textContent = m.stt_gpu
      ? `— running on ${String(m.stt_effective).toUpperCase()}`
      : '— GPU unavailable, using CPU';
  }
  if (m.barge_in !== undefined) $('bargein').checked = !!m.barge_in;
  if (m.attention) $('attention').value = m.attention;
  // STT / TTS engine selectors + install-status hints
  if (m.stt_engine) $('sttengine').value = m.stt_engine;
  if (m.stt_engine_effective !== undefined)
    $('sttenghint').textContent = (m.stt_engine === 'parakeet' && !m.parakeet_installed)
      ? '— not installed, using Whisper' : `— ${m.stt_engine_effective}`;
  if (m.tts_engine) $('ttsengine').value = m.tts_engine;
  if (m.tts_engine_effective !== undefined)
    $('ttsenghint').textContent = (m.tts_engine === 'chatterbox' && !m.chatterbox_installed)
      ? '— not installed, using Kokoro' : `— ${m.tts_engine_effective}`;
  // Cloned voices: built-in + saved clones, selectable by name
  if (m.cloned_voices) {
    const opts = ['<option value="">Built-in Chatterbox voice</option>'].concat(
      m.cloned_voices.map((v) => `<option value="${v.ref}">★ ${v.name}</option>`));
    $('clonevoice').innerHTML = opts.join('');
    $('clonevoice').value = m.clone_ref || '';
  }
  // Show only the controls that apply to the ACTIVE engine (Kokoro has no cloning; Chatterbox
  // ignores the Kokoro voice/speed; Parakeet ignores the Whisper device selector).
  const cbx = m.tts_engine_effective === 'chatterbox';
  toggleRow('clonerow', cbx); toggleRow('cloneaddrow', cbx);
  toggleRow('voicerow', !cbx); toggleRow('speedrow', !cbx);
  if (m.stt_engine_effective !== undefined) {
    const pk = m.stt_engine_effective === 'parakeet';
    toggleRow('sttdevicerow', !pk);
  }
  // Orb color (auto = state-reactive default, else a fixed custom hue)
  if (m.orb_color !== undefined) {
    const auto = (m.orb_color === 'auto' || m.orb_color == null);
    $('orbcolorhint').textContent = auto ? '(auto — reactive)' : '(custom)';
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

// ---- confirm ----
function onConfirm(m) {
  confirmId = m.id; $('confirm-q').textContent = m.question;
  $('confirm-title').textContent = m.danger ? '⚠ Dangerous action' : 'Confirm action';
  $('confirm-hint').classList.toggle('hidden', !listening);   // voice yes/no works with the mic open
  $('confirm').classList.toggle('danger', !!m.danger);
  $('confirm').classList.remove('hidden');
  window.overlay.showApp();
  $('confirm-deny').focus();                 // safe default focused (design §10.6)
}
// Minimal focus trap for the confirm modal: Tab cycles Deny⇄Allow, Escape = deny.
$('confirm').addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape') { ev.preventDefault(); answerConfirm(false); }
  else if (ev.key === 'Tab') {
    ev.preventDefault();
    (document.activeElement === $('confirm-deny') ? $('confirm-allow') : $('confirm-deny')).focus();
  }
});
function answerConfirm(allow) {
  if (confirmId == null) return;
  send({ type: 'confirm_response', id: confirmId, allow });
  confirmId = null; $('confirm').classList.add('hidden');
}

// ---- controls ----
// Typed input — same turn path as voice (core WS "text"; barge-in guarded there).
function sendTyped() {
  const v = $('typebox').value.trim();
  if (!v) return;
  send({ type: 'text', text: v });
  $('typebox').value = '';
}
$('sendbtn').onclick = sendTyped;
$('typebox').onkeydown = (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); sendTyped(); } };

$('listen').onclick = () => send({ type: 'listen_toggle' });   // Start/Stop listening (reflects state)
$('interrupt').onclick = () => send({ type: 'kill' });          // stop current speech/turn
$('newchat').onclick = () => send({ type: 'clear_history' });   // "New chat" — starts a fresh session
$('newchattop').onclick = () => send({ type: 'clear_history' });
$('sidetoggle').onclick = () => $('sidebar').classList.toggle('collapsed');

// Full-page views (Settings / Memory) replace the chat — one open at a time, Esc closes.
function showPage(id) {
  for (const p of ['settings', 'memory']) $(p).classList.toggle('hidden', p !== id);
  $('gear').classList.toggle('active', id === 'settings');
  $('membtn').classList.toggle('active', id === 'memory');
  if (id === 'memory') send({ type: 'get_memory' });
}
$('gear').onclick = () => showPage($('settings').classList.contains('hidden') ? 'settings' : null);
$('settingsclose').onclick = () => showPage(null);
$('memoryclose').onclick = () => showPage(null);
document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape' && $('confirm').classList.contains('hidden')) showPage(null);
});

// Empty-state suggestion chips — one click sends the example ask (same path as typing it).
document.querySelectorAll('.chip').forEach((c) => { c.onclick = () => send({ type: 'text', text: c.dataset.ask }); });

// Voice-clone file picker (no more pasting paths by hand).
$('clonebrowse').onclick = () => $('clonefile').click();
$('clonefile').onchange = () => {
  const f = $('clonefile').files[0];
  if (!f) return;
  const p = (window.overlay.getFilePath && window.overlay.getFilePath(f)) || f.path || '';
  if (p) $('clonepath').value = p;
  if (!$('clonename').value.trim()) $('clonename').value = f.name.replace(/\.[^.]+$/, '');
};
$('bg').onclick = () => window.overlay.hideOverlay();                       // run in background
$('off').onclick = () => { send({ type: 'shutdown' }); window.overlay.turnOff(); };  // turn off agent
window.overlay.onCoreShutdown(() => send({ type: 'shutdown' }));            // tray "Turn off" → stop core
$('orbdesign').onchange = () => send({ type: 'set_orb', value: $('orbdesign').value });   // switch orb style
$('orbcolor').oninput = () => send({ type: 'set_orb_color', value: hexToHue($('orbcolor').value) });
$('orbcolorreset').onclick = () => send({ type: 'set_orb_color', value: 'auto' });   // back to state-reactive default
let orbShown = true;
$('orbtoggle').onclick = () => { orbShown = !orbShown; window.overlay.setOrbVisible(orbShown); syncOrbBtn(); };
function syncOrbBtn() { $('orbtoggle').textContent = orbShown ? 'Hide orb' : 'Show orb'; }
window.overlay.onOrbVisible((v) => { orbShown = v; syncOrbBtn(); });        // stay in sync with tray/background
$('membtn').onclick = () => showPage($('memory').classList.contains('hidden') ? 'memory' : null);
$('memtoggle').onchange = () => send({ type: 'set_memory', on: $('memtoggle').checked });
$('memprofilesave').onclick = () => send({ type: 'set_profile', value: $('memprofile').value.trim() });
$('search').oninput = () => renderSessions();
$('resume').onclick = () => { if (viewing !== null) send({ type: 'resume_session', id: viewing }); };
$('closeview').onclick = () => send({ type: 'get_history' });
$('confirm-allow').onclick = () => answerConfirm(true);
$('confirm-deny').onclick = () => answerConfirm(false);
$('effort').onchange = () => send({ type: 'set_effort', value: $('effort').value });
$('shadow').onchange = () => send({ type: 'set_shadow', on: $('shadow').checked });
$('actions').onchange = () => {
  // High-consequence toggle — confirm before granting mouse/keyboard/run control.
  if ($('actions').checked &&
      !confirm('Enable desktop control?\n\nJarvis will be able to move your mouse, type, and run commands on this computer.')) {
    $('actions').checked = false; return;
  }
  send({ type: 'set_actions', on: $('actions').checked });
};
$('hermes').onchange = () => send({ type: 'set_hermes', on: $('hermes').checked });
$('ttsvoice').onchange = () => send({ type: 'set_voice', value: $('ttsvoice').value });
$('ttsspeed').onchange = () => send({ type: 'set_speed', value: parseFloat($('ttsspeed').value) });
$('ttseffect').onchange = () => send({ type: 'set_effect', value: $('ttseffect').value });
$('ocrdevice').onchange = () => send({ type: 'set_ocr_device', value: $('ocrdevice').value });
$('sttdevice').onchange = () => send({ type: 'set_stt_device', value: $('sttdevice').value });
$('sttengine').onchange = () => send({ type: 'set_stt_engine', value: $('sttengine').value });
$('ttsengine').onchange = () => send({ type: 'set_tts_engine', value: $('ttsengine').value });
$('clonevoice').onchange = () => send({ type: 'set_clone_ref', value: $('clonevoice').value });
$('cloneadd').onclick = () => {
  const n = $('clonename').value.trim(), p = $('clonepath').value.trim();
  if (n && p) { send({ type: 'add_clone_voice', name: n, path: p }); $('clonename').value = ''; $('clonepath').value = ''; }
};
$('cloneremove').onclick = () => {
  const sel = $('clonevoice');
  const name = sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].text.replace(/^★ /, '') : '';
  if (name && sel.value) send({ type: 'remove_clone_voice', name });
};
$('bargein').onchange = () => send({ type: 'set_barge', on: $('bargein').checked });
$('attention').onchange = () => send({ type: 'set_attention', value: $('attention').value });
$('model').oninput = () => refreshDirty('model');
$('vmodel').oninput = () => refreshDirty('vmodel');
document.querySelectorAll('[data-set]').forEach((b) => {
  b.onclick = () => {
    const key = b.dataset.set;
    const val = inputFor(key).value.trim();
    send({ type: key === 'model' ? 'set_model' : 'set_vision_model', value: val });
    saved[key] = val; refreshDirty(key); flashSaved(key);
  };
});

connect();
updateUI();
