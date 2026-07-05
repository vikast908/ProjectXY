// ProjectXY overlay — Electron main process (two windows).
//   orbWin : tiny, always-on-top, voice + state only (never blocks your work)
//   appWin : the control panel — chat history + configuration (opened on demand)

const { app, BrowserWindow, globalShortcut, Tray, Menu, ipcMain, screen, nativeImage } = require('electron');
const path = require('path');

let orbWin = null, appWin = null, tray = null;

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
  orbWin = new BrowserWindow({
    width: size, height: size,
    x: wa.x + wa.width - size - 22,
    y: wa.y + wa.height - size - 22,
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
  appWin = new BrowserWindow({
    width: 860, height: 640, show: false, title: 'ProjectXY — Jarvis',
    backgroundColor: '#FFFFFF', autoHideMenuBar: true,   // match the Tau light theme (no dark flash)
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false },
  });
  appWin.loadFile('app.html');
  appWin.on('close', (e) => { if (!app.isQuiting) { e.preventDefault(); appWin.hide(); } });
}

function toggleApp() { if (appWin) appWin.isVisible() ? appWin.hide() : (appWin.show(), appWin.focus(), syncOrbState()); }
function showApp() { if (appWin) { appWin.show(); appWin.focus(); syncOrbState(); } }
function syncOrbState() { if (appWin && orbWin && !appWin.isDestroyed()) appWin.webContents.send('orb-visible', orbWin.isVisible()); }
function toOrb(name) { if (orbWin && !orbWin.isDestroyed()) orbWin.webContents.send('hotkey', name); }

// Orb show/hide, kept in sync with the panel so it can bring the orb back.
function setOrbVisible(v) {
  if (orbWin && !orbWin.isDestroyed()) { v ? orbWin.show() : orbWin.hide(); }
  if (appWin && !appWin.isDestroyed()) appWin.webContents.send('orb-visible', !!v);
}
// Run in background: hide the orb + panel but keep the tray + global hotkeys alive
// (voice still works via Ctrl+Alt+J). Show again from the tray or the panel.
function hideOverlay() { setOrbVisible(false); if (appWin) appWin.hide(); }
function showOverlay() { setOrbVisible(true); }

// Turn off: tell the Python core to shut down (via whichever window's WebSocket is
// connected), then quit Electron. Send to BOTH renderers so the shutdown gets through
// even if one WS happens to be down.
function turnOff() {
  app.isQuiting = true;
  for (const w of [appWin, orbWin]) {
    try { if (w && !w.isDestroyed()) w.webContents.send('core-shutdown'); } catch (e) { /* */ }
  }
  setTimeout(() => app.quit(), 500);   // let a renderer send the WS shutdown first
}

function registerHotkeys() {
  globalShortcut.register('Control+Alt+J', () => toOrb('talk'));
  globalShortcut.register('Control+Alt+P', () => toOrb('pause'));
  globalShortcut.register('Control+Alt+.', () => toOrb('kill'));
  globalShortcut.register('Control+Alt+O', () => toggleApp());
}

function createTray() {
  tray = new Tray(trayIcon());
  tray.setToolTip('ProjectXY (Jarvis) — click to open panel');
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Open control panel  (Ctrl+Alt+O)', click: showApp },
    { label: 'Talk  (Ctrl+Alt+J)', click: () => toOrb('talk') },
    { label: 'Pause / resume  (Ctrl+Alt+P)', click: () => toOrb('pause') },
    { label: 'STOP  (Ctrl+Alt+.)', click: () => toOrb('kill') },
    { type: 'separator' },
    { label: 'Hide overlay (run in background)', click: hideOverlay },
    { label: 'Show overlay', click: showOverlay },
    { type: 'separator' },
    { label: 'Turn off ProjectXY (quit)', click: turnOff },
  ]));
  tray.on('click', toggleApp);
}

ipcMain.on('set-click-through', (_e, through) => { if (orbWin) orbWin.setIgnoreMouseEvents(!!through, { forward: true }); });
ipcMain.on('toggle-app', toggleApp);
ipcMain.on('show-app', showApp);
ipcMain.on('hide-app', () => { if (appWin) appWin.hide(); });
ipcMain.on('hide-overlay', hideOverlay);
ipcMain.on('show-overlay', showOverlay);
ipcMain.on('set-orb-visible', (_e, v) => setOrbVisible(!!v));
ipcMain.on('turn-off', turnOff);
ipcMain.on('quit', () => { app.isQuiting = true; app.quit(); });

app.whenReady().then(() => { createOrb(); createApp(); createTray(); registerHotkeys(); });
app.on('will-quit', () => globalShortcut.unregisterAll());
app.on('window-all-closed', () => { /* stay alive in the tray */ });
