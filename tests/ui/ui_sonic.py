import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import BASE, launch, stub_terminal, sync_playwright  # noqa: E402

errors = []
with sync_playwright() as p:
    b = launch(p)
    ctx = b.new_context(viewport={"width": 1440, "height": 860})
    stub_terminal(ctx)
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.wait_for_selector("#new-dialog[open]")
    pg.fill("#new-name", "son"); pg.select_option("#new-example", "sonic1"); pg.click("#new-create")
    pg.wait_for_selector("#nodes .node[data-node=iedub03-lf01]")
    print("config mode:", pg.input_value("#config-mode"))
    print("SONiC nodes:", pg.locator("#nodes .node.sonic").count(), "| palette button:", pg.locator("button[data-add=sonic]").count())
    pg.locator("#nodes .node[data-node='iedub03-lf01'] .plate").click()
    print("hint:", "None: management and SSH only" in pg.text_content("#i-msg"))
    b.close()
print("page errors:", errors)
