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
    print("examples:", pg.eval_on_selector_all("#new-example option", "o => o.map(x => x.value)"))
    pg.fill("#new-name", "ieork01"); pg.select_option("#new-example", "branch-ieork01"); pg.click("#new-create")
    pg.wait_for_selector("#nodes .node[data-node=ieork01-wr01]")
    pg.screenshot(path=f"{SHOTS}/branch-design.png")
    pg.click("[data-view=render]")
    pg.wait_for_selector("#alloc table")
    print("summary head:", pg.eval_on_selector_all("#alloc th", "t => t.map(x => x.textContent)"))
    print("wr01 row:", pg.eval_on_selector("#alloc tbody tr", "r => r.innerText.replace(/\\s+/g, ' ')"))
    pg.click("[data-rn='ieork01-wr01']")
    print("config has vrrp:", "vrrp 1 ipv4 10.64.16.1" in pg.text_content("#config"))
    pg.screenshot(path=f"{SHOTS}/branch-configs.png")
    b.close()
print("page errors:", errors)

# naming standard: on in this example; a non-standard name is flagged, and saving lists why
with sync_playwright() as p:
    b = launch(p)
    ctx = b.new_context(viewport={"width": 1440, "height": 860})
    stub_terminal(ctx)
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.wait_for_selector("#nodes .node[data-node=ieork01-wr01]")
    print("naming box checked:", pg.is_checked("#naming-series"))
    pg.click("#nodes .node[data-node=ieork01-as02]")
    pg.fill("#i-name", "switch9"); pg.press("#i-name", "Enter")
    print("rename warning:", pg.text_content("#i-msg"))
    pg.click("#save-design")
    pg.wait_for_function("document.querySelector('#design-msg').textContent.includes('naming')")
    print("save message:", pg.text_content("#design-msg")[:160])
    pg.uncheck("#naming-series")
    pg.click("#save-design")
    pg.wait_for_function("document.querySelector('#design-msg').textContent.startsWith('Saved')")
    print("saved with the standard off:", pg.text_content("#design-msg"))
    b.close()
print("page errors:", errors)
