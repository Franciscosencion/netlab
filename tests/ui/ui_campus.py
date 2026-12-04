import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import BASE, SHOTS, launch, stub_terminal, sync_playwright  # noqa: E402

errors = []
with sync_playwright() as p:
    b = launch(p)
    ctx = b.new_context(viewport={"width": 1440, "height": 860})
    stub_terminal(ctx)
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.wait_for_selector("#new-dialog[open]")
    pg.fill("#new-name", "iedub01"); pg.select_option("#new-example", "campus-iedub01"); pg.click("#new-create")
    pg.wait_for_selector("#nodes .node[data-node=iedub01-cs01]")
    pg.screenshot(path=f"{SHOTS}/campus-design.png")
    pg.click("[data-view=render]")
    pg.wait_for_selector("#alloc table")
    print("summary head:", pg.eval_on_selector_all("#alloc th", "t => t.map(x => x.textContent)"))
    print("lint:", pg.text_content(".lintbox"))
    pg.click("[data-rn='iedub01-cs01']")
    pg.screenshot(path=f"{SHOTS}/campus-configs.png")
    b.close()
print("page errors:", errors)
