"""Stand-ins for xterm.js (normally from a CDN) and the terminal WebSocket, so the UI can be
driven in a headless browser without internet access or a running lab."""
XTERM_STUB = """
window.Terminal = class {
  constructor(o) { this.cols = 100; this.rows = 30; this._d = []; this._r = []; this.text = ""; }
  loadAddon() {} open(host) { this.el = document.createElement('pre'); this.el.className='stub-term'; host.appendChild(this.el); }
  write(d) { this.text += typeof d === 'string' ? d : new TextDecoder().decode(d); this.el.textContent = this.text; }
  onData(cb) { this._d.push(cb); } onResize(cb) { this._r.push(cb); }
  focus() {} dispose() { this.el && this.el.remove(); }
  type(s) { this._d.forEach(cb => cb(s)); }
};
"""
FIT_STUB = "window.FitAddon = { FitAddon: class { fit() {} } };"
WS_STUB = """
window.__sent = [];
window.WebSocket = class {
  constructor(url) { this.url = url; this.readyState = 0; window.__lastWs = this;
    setTimeout(() => { this.readyState = 1; this.onopen && this.onopen();
      this.onmessage && this.onmessage({data: new TextEncoder().encode('connected to ' + url.split('/nodes/')[1].split('/')[0] + '\\r\\n# ').buffer}); }, 30); }
  send(d) { window.__sent.push(d); const m = JSON.parse(d);
    if (m.t === 'in') this.onmessage && this.onmessage({data: new TextEncoder().encode(m.d).buffer}); }
  close() { this.readyState = 3; }
};
"""
