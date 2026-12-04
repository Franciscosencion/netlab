"use strict";
/* Device terminal: xterm.js in the browser, a PTY on the server, a WebSocket between. */

const XTERM_BASE = "https://cdn.jsdelivr.net/npm/@xterm/xterm@5.5.0";
const FIT_BASE = "https://cdn.jsdelivr.net/npm/@xterm/addon-fit@0.10.0";
let xtermLoading = null;

function loadScript(src) {
  return new Promise((ok, fail) => {
    const s = document.createElement("script");
    s.src = src; s.onload = ok; s.onerror = () => fail(new Error(`could not load ${src}`));
    document.head.appendChild(s);
  });
}

function loadXterm() {
  if (window.Terminal && window.FitAddon) return Promise.resolve();
  if (!xtermLoading) {
    const css = document.createElement("link");
    css.rel = "stylesheet"; css.href = `${XTERM_BASE}/css/xterm.min.css`;
    document.head.appendChild(css);
    xtermLoading = loadScript(`${XTERM_BASE}/lib/xterm.min.js`).then(() => loadScript(`${FIT_BASE}/lib/addon-fit.min.js`));
  }
  return xtermLoading;
}

function termTheme() {
  // colours come from the page theme (CSS variables), so terminals match Light, Charcoal or Dark brown
  const css = getComputedStyle(document.documentElement);
  const v = name => css.getPropertyValue(name).trim();
  return {
    background: v("--term-bg"), foreground: v("--term-ink"), cursor: v("--focus"),
    selectionBackground: v("--fabric") + "55", black: v("--term-bg"),
    blue: "#6ea0ff", cyan: "#58c4d0", green: "#5cc98a", magenta: "#c79bf2",
    red: "#ef7b6e", white: v("--term-ink"), yellow: "#f0c05a",
  };
}

class NodeTerminal {
  /** onState(state) gets "connecting" | "open" | "closed" | "error" */
  constructor(host, lab, node, onState = () => {}) {
    this.host = host; this.lab = lab; this.node = node; this.onState = onState;
    this.ws = null; this.term = null; this.fit = null; this.disposed = false;
  }

  async start() {
    try {
      await loadXterm();
    } catch (e) {
      this.host.innerHTML = `<p class="term-msg">The terminal component could not be loaded from cdn.jsdelivr.net. ` +
        `Check this computer's internet access, or use the SSH command on the Lab tab.</p>`;
      this.onState("error");
      return;
    }
    if (this.disposed) return;
    this.term = new window.Terminal({
      fontFamily: 'ui-monospace, "Cascadia Mono", Consolas, monospace', fontSize: 13,
      cursorBlink: true, scrollback: 5000, theme: termTheme(), allowProposedApi: false,
    });
    this.fit = new window.FitAddon.FitAddon();
    this.term.loadAddon(this.fit);
    this.term.open(this.host);
    this.safeFit();
    this.term.onData(d => this.send({ t: "in", d }));
    this.term.onResize(({ cols, rows }) => this.send({ t: "resize", cols, rows }));
    this.ro = new ResizeObserver(() => this.safeFit());
    this.ro.observe(this.host);
    this.connect();
  }

  safeFit() {
    if (!this.fit || !this.host.offsetWidth || !this.host.offsetHeight) return;
    try { this.fit.fit(); } catch { /* not visible yet */ }
  }

  connect() {
    if (!this.term || this.disposed) return;
    if (this.ws) { this.ws.onclose = null; this.ws.close(); }
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const q = `cols=${this.term.cols}&rows=${this.term.rows}`;
    const ws = new WebSocket(`${proto}://${location.host}/api/labs/${encodeURIComponent(this.lab)}/nodes/${encodeURIComponent(this.node)}/terminal?${q}`);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    this.onState("connecting");
    ws.onopen = () => { this.onState("open"); this.term.focus(); };
    ws.onmessage = ev => this.term.write(typeof ev.data === "string" ? ev.data : new Uint8Array(ev.data));
    ws.onclose = () => {
      if (this.disposed) return;
      this.term.write("\r\n\x1b[2m[disconnected: use Reconnect to open a new session]\x1b[0m\r\n");
      this.onState("closed");
    };
    ws.onerror = () => this.onState("error");
  }

  applyTheme() { if (this.term) this.term.options.theme = termTheme(); }

  send(obj) { if (this.ws && this.ws.readyState === 1) this.ws.send(JSON.stringify(obj)); }
  focus() { if (this.term) { this.safeFit(); this.term.focus(); } }

  dispose() {
    this.disposed = true;
    if (this.ro) this.ro.disconnect();
    if (this.ws) { this.ws.onclose = null; this.ws.close(); }
    if (this.term) this.term.dispose();
  }
}

window.NodeTerminal = NodeTerminal;
