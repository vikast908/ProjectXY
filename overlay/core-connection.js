// Only the Electron main process reads connection credentials.
const WebSocket = require('ws');
const fs = require('fs');
const path = require('path');

class CoreConnection {
  constructor(publish) {
    this.publish = publish;
    this.online = false;
    this.snapshot = new Map();
  }
  connect() {
    clearTimeout(this.timer);
    let endpoint;
    try {
      const root = process.env.PROJECTXY_PROFILE || path.resolve(__dirname, '..');
      endpoint = JSON.parse(fs.readFileSync(path.join(root, 'data', 'core-endpoint.json'), 'utf8'));
      if (endpoint.version !== 1 || !Number.isInteger(endpoint.port) || endpoint.port < 1 || endpoint.port > 65535)
        throw new Error('Incompatible endpoint');
    } catch {
      this.timer = setTimeout(() => this.connect(), 1000);
      return;
    }
    const ws = this.ws = new WebSocket('ws://127.0.0.1:' + endpoint.port, { handshakeTimeout: 4000 });
    const timeout = setTimeout(() => ws.terminate(), 6000);
    ws.on('open', () => {
      if (this.ws !== ws) return;
      ws.send(JSON.stringify({ type: 'hello', version: 1, token: endpoint.token }));
    });
    ws.on('error', () => ws.terminate());
    ws.on('message', raw => {
      if (this.ws !== ws) return;
      let msg;
      try { msg = JSON.parse(raw); } catch { ws.terminate(); return; }
      if (!this.online) {
        if (msg.type !== 'welcome' || msg.instance !== endpoint.instance) return ws.terminate();
        clearTimeout(timeout);
        this.online = true;
        this.publish({ type: 'connection', online: true });
        return;
      }
      if (['state','recording','speaking','capabilities','config','sessions','memory_state',
           'orb','orb_color','ready'].includes(msg.type)) this.snapshot.set(msg.type, msg);
      if (msg.type === 'confirm_request' || msg.status === 'preview') this.snapshot.set('decision', msg);
      if (msg.type === 'decision_closed') this.snapshot.delete('decision');
      this.publish(msg);
    });
    ws.on('close', () => {
      clearTimeout(timeout);
      if (this.ws !== ws) return;
      this.ws = null;
      this.online = false;
      this.snapshot.clear();
      this.publish({ type: 'connection', online: false });
      clearTimeout(this.timer);
      this.timer = setTimeout(() => this.connect(), 1000);
    });
  }
  send(message) {
    if (!this.online || !this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(message));
    return true;
  }
}
module.exports = CoreConnection;
