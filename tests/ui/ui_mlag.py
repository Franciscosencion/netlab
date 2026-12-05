import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import BASE, SHOTS, launch, stub_terminal, sync_playwright  # noqa: E402


def render(lab):
    try:
        return json.load(urllib.request.urlopen(urllib.request.Request(f"{BASE}/api/labs/{lab}/render", method="POST")))
    except urllib.error.HTTPError as e:
        return {"error": e.read().decode()[:200]}


errors = []
with sync_playwright() as p:
    b = launch(p)
    ctx = b.new_context(viewport={"width": 1440, "height": 860})
    stub_terminal(ctx)
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.wait_for_selector("#new-dialog[open]")
    pg.fill("#new-name", "mix"); pg.select_option("#new-example", "evpnmix"); pg.click("#new-create")
    pg.wait_for_selector("#nodes .node[data-node=iedub02-lf01]")
    print("MLAG badges:", pg.locator("#nodes .mlag-badge").count(), "| peer-links:", pg.locator("#links .link.peer").count())
    plate = lambda n: pg.locator(f"#nodes .node[data-node='{n}'] .plate")
    plate("iedub02-lf01").click()
    print("lf01 MLAG box ticked:", pg.is_checked("#i-mlag"))
    plate("h1").click()
    print("no MLAG box on a host:", pg.locator("#i-mlag").count() == 0)

    # tick lf03 alone: rendering explains the missing peer
    plate("iedub02-lf03").click(); pg.check("#i-mlag")
    pg.click("#save-design"); pg.wait_for_function("document.querySelector('#design-msg').textContent.startsWith('Saved')")
    print("lf03 alone:", render("mix").get("error", "rendered?!"))

    # tick lf04 too (multi-select), cable them: a second MLAG pair
    plate("iedub02-lf03").click()
    pg.keyboard.down("Shift"); plate("iedub02-lf04").click(); pg.keyboard.up("Shift")
    pg.check("#i-mlag")
    pg.evaluate("""S.design.links.push({a: {node: 'iedub02-lf03', iface: 'eth7'}, b: {node: 'iedub02-lf04', iface: 'eth7'}});
                   markDirty(); drawCanvas();""")
    print("MLAG badges:", pg.locator("#nodes .mlag-badge").count(), "| peer-links:", pg.locator("#links .link.peer").count())
    pg.locator("#links .link.peer").last.locator("line.hit").click(force=True)
    print("link panel:", pg.text_content("#inspector h2"))
    pg.screenshot(path=f"{SHOTS}/40-mlag-design.png")
    pg.click("#save-design"); pg.wait_for_function("document.querySelector('#design-msg').textContent.startsWith('Saved')")
    lab = json.load(urllib.request.urlopen(BASE + "/api/labs/mix"))
    print("saved mlag lines:", sum("mlag: true" in l for l in lab["design_yaml"].splitlines()))
    r = render("mix")
    lf03 = r["configs"]["iedub02-lf03"]
    print("lf03 now MLAG:", "mlag configuration" in lf03, "| h2 mlag 11:", "   mlag 11\n" in lf03,
          "| no ESI:", "evpn ethernet-segment" not in lf03)
    b.close()
print("page errors:", errors)
