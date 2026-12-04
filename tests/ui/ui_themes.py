import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import BASE, SHOTS, launch, stub_terminal, sync_playwright  # noqa: F401
from stubs import FIT_STUB, WS_STUB, XTERM_STUB  # noqa: F401
XTERM_STUB2 = XTERM_STUB.replace("constructor(o) {", "constructor(o) { window.__themes = (window.__themes||[]); window.__themes.push(o.theme.background); this.options = {}; ")
errors = []
with sync_playwright() as p:
    b = launch(p)
    ctx = b.new_context(viewport={"width": 1440, "height": 820})
    ctx.add_init_script(WS_STUB)
    ctx.route("**/@xterm/xterm@*/lib/xterm.min.js", lambda r: r.fulfill(body=XTERM_STUB2, content_type="text/javascript"))
    ctx.route("**/@xterm/addon-fit@*/lib/addon-fit.min.js", lambda r: r.fulfill(body=FIT_STUB, content_type="text/javascript"))
    ctx.route("**/@xterm/xterm@*/css/xterm.min.css", lambda r: r.fulfill(body="", content_type="text/css"))
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.wait_for_selector("#new-dialog[open]")
    pg.fill("#new-name", "dc1"); pg.select_option("#new-example", "evpnmh"); pg.click("#new-create")
    pg.wait_for_selector("#nodes .node[data-node=h1]")
    pg.locator("#nodes .node[data-node=iedub02-lf01] .plate").click()
    pg.click("[data-view=lab]"); pg.click("#deploy")
    pg.wait_for_function("document.querySelector('#lab-state').textContent.startsWith('7 of 7')", timeout=15000)
    for theme in ("light", "charcoal", "brown"):
        pg.select_option("#theme", theme)
        pg.click("[data-view=design]"); pg.wait_for_timeout(300)
        pg.locator("#nodes .node[data-node=iedub02-lf01] .plate").click()
        pg.screenshot(path=f"{SHOTS}/theme-{theme}-design.png")
        bg = pg.evaluate("getComputedStyle(document.querySelector('.canvas-wrap svg .paper') ? document.body : document.body).backgroundColor")
        print(theme, "body bg:", bg, "| panel:", pg.evaluate("getComputedStyle(document.querySelector('.side')).backgroundColor"),
              "| plate:", pg.evaluate("getComputedStyle(document.querySelector('#nodes .plate')).fill"))
    pg.click("[data-view=topology]"); pg.wait_for_timeout(2300)
    pg.click("#t-nodes .node[data-node=iedub02-lf01]")
    pg.wait_for_function("document.querySelectorAll('.term-tab i.open').length === 1")
    pg.screenshot(path=f"{SHOTS}/theme-brown-topology.png")
    print("xterm created with bg:", pg.evaluate("window.__themes"))
    pg.select_option("#theme", "charcoal")
    print("live theme switch on open terminal:", pg.evaluate("S.terms[0].term.term.options.theme.background"))
    pg.reload(); pg.wait_for_selector("#nodes .node")
    print("after reload:", pg.evaluate("document.documentElement.dataset.theme"), pg.input_value("#theme"))
    b.close()
print("errors:", errors)
