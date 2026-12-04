import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import BASE, SHOTS, launch, stub_terminal, sync_playwright  # noqa: F401
from stubs import FIT_STUB, WS_STUB, XTERM_STUB  # noqa: F401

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
errors = []
with sync_playwright() as p:
    b = launch(p)
    ctx = b.new_context(viewport={"width": 1500, "height": 860})
    ctx.add_init_script(WS_STUB)
    ctx.route("**/@xterm/xterm@*/lib/xterm.min.js", lambda r: r.fulfill(body=XTERM_STUB, content_type="text/javascript"))
    ctx.route("**/@xterm/addon-fit@*/lib/addon-fit.min.js", lambda r: r.fulfill(body=FIT_STUB, content_type="text/javascript"))
    ctx.route("**/@xterm/xterm@*/css/xterm.min.css", lambda r: r.fulfill(body="", content_type="text/css"))
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.wait_for_selector("#new-dialog[open]")
    pg.fill("#new-name", "dc1"); pg.select_option("#new-example", "evpnmh"); pg.click("#new-create")
    pg.wait_for_selector("#nodes .node[data-node=h1]")

    # topology before deploy: devices not clickable into terminals
    pg.click("[data-view=topology]")
    pg.click("#t-nodes .node[data-node=iedub02-lf01]")
    print("hint before deploy:", pg.text_content(".topo-hint"))

    pg.click("[data-view=lab]")
    print("ssh before deploy:", pg.is_disabled("#ssh-toggle"), "|", pg.text_content("#ssh-note"))
    pg.click("#deploy")
    pg.wait_for_function("document.querySelector('#lab-state').textContent.startsWith('7 of 7')", timeout=15000)

    pg.click("[data-view=topology]")
    pg.wait_for_timeout(2300)  # one poll so LEDs are green
    pg.click("#t-nodes .node[data-node=iedub02-lf01]")
    pg.click("#t-nodes .node[data-node=iedub02-lf01]")
    pg.click("#t-nodes .node[data-node=h1]")
    pg.wait_for_function("document.querySelectorAll('.term-tab i.open').length === 3")
    print("tabs:", pg.eval_on_selector_all(".term-tab span", "e => e.map(x => x.textContent)"))
    print("active:", pg.text_content(".term-tab[aria-selected=true] span"))
    print("ws urls:", pg.evaluate("window.__lastWs.url.replace(location.host, 'HOST')"))
    pg.evaluate("document.querySelector('.term-pane:not([hidden]) .stub-term') && 0")
    # type into the active terminal through the xterm onData path
    pg.evaluate("S.terms.find(t => t.id === S.activeTerm).term.term.type('show version\\r')")
    print("sent:", pg.evaluate("window.__sent.slice(-1)[0]"))
    print("visible text:", repr(pg.text_content(".term-pane:not([hidden]) .stub-term")))
    pg.click(".term-tab:nth-child(1)")
    print("after click tab1:", pg.text_content(".term-tab[aria-selected=true] span"))
    pg.screenshot(path=f"{SHOTS}/9-topology-terms.png")
    pg.click(".term-tab:nth-child(2) .x")
    print("after close:", pg.eval_on_selector_all(".term-tab span", "e => e.map(x => x.textContent)"))

    with ctx.expect_page() as popup:
        pg.click("#term-popout")
    pop = popup.value
    pop.wait_for_selector(".stub-term")
    pop.wait_for_function("document.querySelector('#state').textContent === 'connected'")
    print("popout title:", pop.title(), "| header:", pop.text_content("#title"), "| text:", repr(pop.text_content(".stub-term")))
    print("tabs left in main:", pg.eval_on_selector_all(".term-tab span", "e => e.map(x => x.textContent)"))
    pop.close()

    pg.click("[data-view=lab]")
    pg.click("#ssh-toggle")
    pg.wait_for_selector("#ssh-rows tr")
    print("ssh rows:", pg.eval_on_selector_all("#ssh-rows tr", "rs => rs.slice(0,2).map(r => r.innerText.replace(/\\s+/g,' '))"))
    print("cfg link:", pg.get_attribute("#ssh-cfg", "href"), pg.is_visible("#ssh-cfg"))
    pg.screenshot(path=f"{SHOTS}/10-ssh.png")
    b.close()
print("page errors:", errors)
