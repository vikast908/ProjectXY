// ProjectXY overlay — Electron main process (two windows).
//   orbWin : tiny, always-on-top, voice + state only (never blocks your work)
//   appWin : the control panel — chat history + configuration (opened on demand)

const { app, BrowserWindow, globalShortcut, Tray, Menu, ipcMain, screen, nativeImage } = require('electron');
const fs = require('fs');
const path = require('path');

let orbWin = null, appWin = null, tray = null;

// ---- window-state persistence (orb position + panel bounds survive restarts) ----
const statePath = () => path.join(app.getPath('userData'), 'window-state.json');
function loadState() {
  try { return JSON.parse(fs.readFileSync(statePath(), 'utf8')); } catch (e) { return {}; }
}
function saveState(patch) {
  try { fs.writeFileSync(statePath(), JSON.stringify({ ...loadState(), ...patch })); } catch (e) { /* */ }
}
// A remembered position is only trusted if it's still on a connected display
// (monitors get unplugged); otherwise fall back to the default placement.
function onSomeDisplay(x, y, w, h) {
  return screen.getAllDisplays().some((d) => {
    const a = d.workArea;
    return x + w > a.x + 8 && x < a.x + a.width - 8 && y + h > a.y + 8 && y < a.y + a.height - 8;
  });
}

function trayIcon() {
  try {
    const img = nativeImage.createFromPath(path.join(__dirname, 'assets', 'tray.png'));
    if (!img.isEmpty()) return img;
  } catch (e) { /* fall through */ }
  return nativeImage.createFromDataURL(
    'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==');
}

function createOrb() {
  const wa = screen.getPrimaryDisplay().workArea;
  const size = 150;
  const saved = loadState().orb;
  const pos = (saved && onSomeDisplay(saved.x, saved.y, size, size))
    ? saved
    : { x: wa.x + wa.width - size - 22, y: wa.y + wa.height - size - 22 };
  orbWin = new BrowserWindow({
    width: size, height: size,
    x: pos.x, y: pos.y,
    transparent: true, frame: false, resizable: false, movable: false,
    focusable: false, skipTaskbar: true, hasShadow: false, fullscreenable: false,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false },
  });
  orbWin.setAlwaysOnTop(true, 'screen-saver');
  orbWin.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  // Tiny window + click-through everywhere except the orb itself → never blocks work.
  orbWin.setIgnoreMouseEvents(true, { forward: true });
  orbWin.loadFile('orb.html');
}

function createApp() {
  const saved = loadState().panel;
  const bounds = (saved && onSomeDisplay(saved.x, saved.y, saved.width, saved.height))
    ? saved
    : { width: 980, height: 680 };
  appWin = new BrowserWindow({
    ...bounds, minWidth: 680, minHeight: 480, show: false, title: 'ProjectXY — Jarvis',
    backgroundColor: '#FFFFFF', autoHideMenuBar: true,   // match the Tau light theme (no dark flash)
    titleBarStyle: 'hidden',
    titleBarOverlay: { color: '#FFFFFF', symbolColor: '#0F172A', height: 46 },
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false,
      // The panel is created hidden — Chromium throttles hidden renderers' timers, which
      // froze the 1s WS-reconnect loop: the panel showed "connecting…" long after the core
      // was up, until the window was opened. It runs no rAF, so this costs nothing.
      backgroundThrottling: false,
    },
  });
  appWin.loadFile('app.html');
  appWin.on('close', (e) => { if (!app.isQuiting) { e.preventDefault(); appWin.hide(); } });
  // Remember size/position across restarts (debounced — 'move'/'resize' fire continuously).
  let saveT = null;
  const queueSave = () => {
    clearTimeout(saveT);
    saveT = setTimeout(() => {
      if (appWin && !appWin.isDestroyed() && appWin.isVisible() && !appWin.isMinimized())
        saveState({ panel: appWin.getBounds() });
    }, 600);
  };
  appWin.on('move', queueSave);
  appWin.on('resize', queueSave);
}

function toggleApp() { if (appWin) appWin.isVisible() ? appWin.hide() : (appWin.show(), appWin.focus(), syncOrbState()); }
function showApp() { if (appWin) { appWin.show(); appWin.focus(); syncOrbState(); } }
function syncOrbState() { if (appWin && orbWin && !appWin.isDestroyed()) appWin.webContents.send('orb-visible', orbWin.isVisible()); }


// Orb show/hide, kept in sync with the panel so it can bring the orb back.
function setOrbVisible(v) {
  if (orbWin && !orbWin.isDestroyed()) { v ? orbWin.show() : orbWin.hide(); }
  if (appWin && !appWin.isDestroyed()) appWin.webContents.send('orb-visible', !!v);
}
// Run in background: hide the orb + panel but keep the tray + global hotkeys alive
// (voice still works via Ctrl+Alt+J). Show again from the tray or the panel.
function hideOverlay() { setOrbVisible(false); if (appWin) appWin.hide(); }
function showOverlay() { setOrbVisible(true); }

const CoreConnection = require('./core-connection');
let quitting = false, previewRaised = false;
const orbEvents = new Set(['connection','state','recording','speaking','level','orb','orb_color','decision_closed']);
function deliver(win, msg) {
  if (!win || win.isDestroyed()) return;
  if (win === orbWin && !orbEvents.has(msg.type)) {
    if (msg.type !== 'confirm_request' && msg.status !== 'preview') return;
    msg = { type: 'action', status: 'preview' };
  }
  win.webContents.send('core-event', msg);
}
const core = new CoreConnection(msg => {
  const hasApp = appWin && !appWin.isDestroyed();
  if (msg.status === 'preview' && hasApp && !appWin.isVisible()) {
    previewRaised = true;
    appWin.showInactive();
  }
  if ((msg.type === 'decision_closed' || (msg.type === 'connection' && !msg.online)) && previewRaised) {
    if (hasApp && !appWin.isFocused()) appWin.hide();
    previewRaised = false;
  }
  if (msg.type === 'recording' || msg.type === 'connection') {
    const state = core.online ? (core.snapshot.get('recording')?.on ? 'Mic on' : 'Mic off') : 'Reconnecting';
    tray?.setToolTip('ProjectXY · ' + state);
  }
  if (quitting && msg.type === 'state' && msg.state === 'off') {
    app.isQuiting = true;
    app.quit();
    return;
  }
  deliver(appWin, msg);
  deliver(orbWin, msg);
});
function turnOff() {
  if (quitting) return;
  quitting = true;
  if (!core.send({ type: 'shutdown' })) return shutdownFailed();
  setTimeout(() => { if (!app.isQuiting) shutdownFailed(); }, 18000);
}
function shutdownFailed() {
  quitting = false;
  showApp();
  deliver(appWin, { type: 'notice', text: 'Could not confirm shutdown. Check the core and retry.' });
}
function control(name) {
  const type = { talk: 'listen_toggle', pause: core.snapshot.get('state')?.state === 'paused' ? 'resume' : 'pause', kill: 'kill' }[name];
  if (!core.send({ type })) showApp();
}
function registerHotkeys() {
  const failed = [];
  for (const [key, action] of Object.entries({ J:'talk', P:'pause', '.':'kill', O:'panel' })) {
    const chord = 'Control+Alt+' + key;
    if (!globalShortcut.register(chord, action === 'panel' ? toggleApp : () => control(action))) failed.push(chord);
  }
  if (failed.length) tray?.displayBalloon({ title: 'Shortcuts unavailable', content: failed.join(', ') });
}
ipcMain.on('core-ready', ev => {
  const win = BrowserWindow.fromWebContents(ev.sender);
  if (win !== appWin && win !== orbWin) return;
  deliver(win, { type: 'connection', online: core.online });
  for (const msg of core.snapshot.values()) deliver(win, msg);
  if (win === appWin) core.send({ type: 'get_history' });
});
ipcMain.on('core-command', (ev, msg) => {
  if (!msg || typeof msg !== 'object') return;
  const fromApp = appWin && !appWin.isDestroyed() && ev.sender === appWin.webContents;
  const fromOrb = orbWin && !orbWin.isDestroyed() && ev.sender === orbWin.webContents;
  if (!fromApp && !(fromOrb && msg.type === 'listen_toggle')) return;
  if (!core.send(msg)) {
    if (fromOrb) showApp();
    deliver(appWin, { type: 'ack', ok: false, requestId: msg.requestId, error: 'Offline. Try again when connected.' });
  }
});

function createTray() {
  tray = new Tray(trayIcon());
  tray.setToolTip('ProjectXY (Jarvis) — click to open panel');
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Open control panel  (Ctrl+Alt+O)', click: showApp },
    { label: 'Talk  (Ctrl+Alt+J)', click: () => control('talk') },
    { label: 'Pause / resume  (Ctrl+Alt+P)', click: () => control('pause') },
    { label: 'STOP  (Ctrl+Alt+.)', click: () => control('kill') },
    { type: 'separator' },
    { label: 'Hide overlay (run in background)', click: hideOverlay },
    { label: 'Show overlay', click: showOverlay },
    { type: 'separator' },
    { label: 'Turn off ProjectXY (quit)', click: turnOff },
  ]));
  tray.on('click', toggleApp);
}

ipcMain.on('set-click-through', (_e, through) => { if (orbWin) orbWin.setIgnoreMouseEvents(!!through, { forward: true }); });
// Orb drag: renderer streams screen-coord deltas; on release, clamp fully on-screen + persist.
ipcMain.on('orb-drag', (_e, { dx, dy }) => {
  if (!orbWin || orbWin.isDestroyed()) return;
  const [x, y] = orbWin.getPosition();
  orbWin.setPosition(x + Math.round(dx), y + Math.round(dy));
});
ipcMain.on('orb-drag-end', () => {
  if (!orbWin || orbWin.isDestroyed()) return;
  let [x, y] = orbWin.getPosition();
  const [w, h] = orbWin.getSize();
  const a = screen.getDisplayNearestPoint({ x: x + w / 2, y: y + h / 2 }).workArea;
  x = Math.max(a.x, Math.min(x, a.x + a.width - w));
  y = Math.max(a.y, Math.min(y, a.y + a.height - h));
  orbWin.setPosition(x, y);
  saveState({ orb: { x, y } });
});
ipcMain.on('toggle-app', toggleApp);
ipcMain.on('show-app', showApp);
ipcMain.on('hide-app', () => { if (appWin) appWin.hide(); });
ipcMain.on('hide-overlay', hideOverlay);
ipcMain.on('show-overlay', showOverlay);
ipcMain.on('set-orb-visible', (_e, v) => setOrbVisible(!!v));
ipcMain.on('turn-off', turnOff);
ipcMain.on('quit', () => { app.isQuiting = true; app.quit(); });

app.on('web-contents-created', (_event, contents) => {
  contents.on('will-navigate', event => event.preventDefault());
  contents.setWindowOpenHandler(() => ({ action: 'deny' }));
});
app.whenReady().then(() => { createOrb(); createApp(); createTray(); registerHotkeys(); core.connect(); });
app.on('will-quit', () => globalShortcut.unregisterAll());
app.on('window-all-closed', () => { /* stay alive in the tray */ });
