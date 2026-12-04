import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import json, urllib.request
from common import BASE, SHOTS, launch, stub_terminal, sync_playwright  # noqa: F401
from stubs import FIT_STUB, WS_STUB, XTERM_STUB  # noqa: F401

def ui(pg, n):
    return pg.evaluate(f"S.design.nodes['{n}'].ui")
def box(pg, n):
    return pg.locator(f"#nodes .node[data-node={n}] .plate").bounding_box()

errors = []
with sync_playwright() as p:
    b = launch(p)
    ctx = b.new_context(viewport={"width": 1500, "height": 880})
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
    pg.wait_for_timeout(300)
    print("zoom after open (fit):", pg.text_content("#zoom-design .zl"))

    # --- box select both leaves
    a, c = box(pg, "iedub02-lf01"), box(pg, "iedub02-lf02")
    x0, y0 = a["x"] - 20, a["y"] - 15
    x1, y1 = c["x"] + c["width"] + 20, c["y"] + c["height"] + 15
    pg.mouse.move(x0, y0); pg.mouse.down(); pg.mouse.move(x1, y1, steps=6); pg.mouse.up()
    print("band selected:", sorted(pg.evaluate("[...S.sel]")), "| inspector:", pg.text_content("#inspector h2"))

    # --- group drag: move iedub02-lf01, iedub02-lf02 follows
    before = (ui(pg, "iedub02-lf01"), ui(pg, "iedub02-lf02"), ui(pg, "iedub02-sp01"))
    bb = box(pg, "iedub02-lf01")
    pg.mouse.move(bb["x"] + 40, bb["y"] + 20); pg.mouse.down(); pg.mouse.move(bb["x"] + 40, bb["y"] + 140, steps=8); pg.mouse.up()
    after = (ui(pg, "iedub02-lf01"), ui(pg, "iedub02-lf02"), ui(pg, "iedub02-sp01"))
    print("iedub02-lf01 dy:", after[0]["y"] - before[0]["y"], "iedub02-lf02 dy:", after[1]["y"] - before[1]["y"], "iedub02-sp01 dy:", after[2]["y"] - before[2]["y"])

    # --- shift-click adds, ctrl+A all, escape clears, plain click single
    pg.keyboard.down("Shift"); pg.locator("#nodes .node[data-node=h2] .plate").click(); pg.keyboard.up("Shift")
    print("after shift-click h2:", sorted(pg.evaluate("[...S.sel]")))
    pg.locator("#canvas .paper").click(position={"x": 5, "y": 5})
    pg.keyboard.press("Control+a"); print("ctrl+a:", len(pg.evaluate("[...S.sel]")))
    pg.keyboard.press("Escape"); print("escape:", len(pg.evaluate("[...S.sel]")))

    # --- zoom buttons, wheel, space-drag pan
    pg.click("#zoom-design [data-z=reset]"); print("reset:", pg.text_content("#zoom-design .zl"))
    pg.click("#zoom-design [data-z=in]"); pg.click("#zoom-design [data-z=in]"); print("in x2:", pg.text_content("#zoom-design .zl"))
    pg.mouse.move(900, 400); pg.mouse.wheel(0, 400); pg.wait_for_timeout(100); print("after wheel down:", pg.text_content("#zoom-design .zl"))
    t0 = pg.evaluate("[designVP.tx, designVP.ty]")
    pg.mouse.move(800, 600); pg.keyboard.down("Space"); pg.mouse.down(); pg.mouse.move(900, 650, steps=5); pg.mouse.up(); pg.keyboard.up("Space")
    t1 = pg.evaluate("[designVP.tx, designVP.ty]")
    print("space-pan moved by:", round(t1[0] - t0[0]), round(t1[1] - t0[1]), "| selection unchanged:", len(pg.evaluate("[...S.sel]")))
    pg.click("#zoom-design [data-z=fit]")

    # --- internet checkbox
    pg.locator("#nodes .node[data-node=h1] .plate").click()
    pg.check("#i-net")
    print("globe on h1:", pg.locator("#nodes .node[data-node=h1] .globe").count(), "| on h2:", pg.locator("#nodes .node[data-node=h2] .globe").count())
    pg.locator("#nodes .node[data-node=iedub02-lf01] .plate").click()
    pg.keyboard.down("Shift"); pg.locator("#nodes .node[data-node=iedub02-lf02] .plate").click(); pg.keyboard.up("Shift")
    pg.check("#i-net")
    pg.screenshot(path=f"{SHOTS}/11-design-select.png")
    pg.click("#save-design")
    pg.wait_for_function("document.querySelector('#design-msg').textContent.startsWith('Saved')")
    lab = json.load(urllib.request.urlopen(BASE + "/api/labs/dc1"))
    print("saved yaml internet lines:", [l.strip() for l in lab["design_yaml"].splitlines() if "internet" in l][:5])
    r = json.load(urllib.request.urlopen(urllib.request.Request(BASE + "/api/labs/dc1/render", method="POST")))
    print("iedub02-lf01 default route:", "ip route 0.0.0.0/0 172.20.20.1" in r["configs"]["iedub02-lf01"], "| iedub02-sp01:", "ip route 0.0.0.0/0" in r["configs"]["iedub02-sp01"])
    topo = r["topology"]
    print("h1 blocks internet:", "ip route del default" in topo.split("h2:")[0].split("h1:")[1], "| h2 blocks:", "ip route del default" in topo.split("h2:")[1].split("h3:")[0])

    # --- topology: zoom/pan + dock bottom + splitter
    pg.click("[data-view=lab]"); pg.click("#deploy")
    pg.wait_for_function("document.querySelector('#lab-state').textContent.startsWith('7 of 7')", timeout=15000)
    pg.click("[data-view=topology]"); pg.wait_for_timeout(2300)
    pg.click("#t-nodes .node[data-node=iedub02-lf01]"); pg.click("#t-nodes .node[data-node=h1]")
    pg.wait_for_function("document.querySelectorAll('.term-tab i.open').length === 2")
    tz = pg.evaluate("[topoVP.tx, topoVP.ty]")
    pg.mouse.move(300, 700); pg.mouse.down(); pg.mouse.move(380, 740, steps=5); pg.mouse.up()
    print("topology pan:", [round(a - b) for a, b in zip(pg.evaluate("[topoVP.tx, topoVP.ty]"), tz)], "| tabs still 2:", pg.locator(".term-tab").count())
    pg.click("#zoom-topo [data-z=fit]")
    pg.click("#term-dock")
    cv, tp = pg.locator(".topo-canvas").bounding_box(), pg.locator(".term-panel").bounding_box()
    print("dock bottom: panel below canvas:", tp["y"] >= cv["y"] + cv["height"] - 1, "| full width:", round(tp["width"]), "| button:", pg.text_content("#term-dock"))
    sp = pg.locator("#splitter").bounding_box()
    h0 = tp["height"]
    pg.mouse.move(sp["x"] + 200, sp["y"] + 2); pg.mouse.down(); pg.mouse.move(sp["x"] + 200, sp["y"] - 150, steps=6); pg.mouse.up()
    print("panel height grew by:", round(pg.locator(".term-panel").bounding_box()["height"] - h0))
    pg.screenshot(path=f"{SHOTS}/12-topology-bottom.png")
    pg.reload(); pg.wait_for_selector("#nodes .node"); pg.click("[data-view=topology]")
    print("after reload dock:", pg.evaluate("document.querySelector('#view-topology').className"), pg.evaluate("localStorage.getItem('dock-size')"))
    b.close()
print("page errors:", errors)
