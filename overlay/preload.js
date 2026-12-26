// Bridge for both windows (orb + app).
const { contextBridge, ipcRenderer, clipboard, webUtils } = require('electron');

contextBridge.exposeInMainWorld('overlay', {
  copyText: (text) => clipboard.writeText(String(text ?? '')),           // app: copy a chat message
  // real filesystem path of a picked <input type=file> file (voice-clone Browse…)
  getFilePath: (file) => {
    try { return webUtils.getPathForFile(file); } catch (e) { return (file && file.path) || ''; }
  },
  subscribe: cb => {
    ipcRenderer.on('core-event', (_e, msg) => cb(msg));
    ipcRenderer.send('core-ready');
  },
  command: msg => ipcRenderer.send('core-command', msg),
  setClickThrough: (through) => ipcRenderer.send('set-click-through', through), // orb
  orbDrag: (dx, dy) => ipcRenderer.send('orb-drag', { dx, dy }),        // orb: reposition
  orbDragEnd: () => ipcRenderer.send('orb-drag-end'),                   // orb: clamp + persist
  toggleApp: () => ipcRenderer.send('toggle-app'),
  showApp: () => ipcRenderer.send('show-app'),
  hideApp: () => ipcRenderer.send('hide-app'),
  hideOverlay: () => ipcRenderer.send('hide-overlay'),   // app: run in background
  showOverlay: () => ipcRenderer.send('show-overlay'),
  setOrbVisible: (v) => ipcRenderer.send('set-orb-visible', v),           // app: show/hide the orb
  onOrbVisible: (cb) => ipcRenderer.on('orb-visible', (_e, v) => cb(v)),
  turnOff: () => ipcRenderer.send('turn-off'),           // app: quit Electron (after WS shutdown)
  onCoreShutdown: (cb) => ipcRenderer.on('core-shutdown', () => cb()),
  quit: () => ipcRenderer.send('quit'),
});
