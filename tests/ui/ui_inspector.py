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
    pg.fill("#new-name", "campus"); pg.click("#new-create")
    pg.wait_for_selector("#empty:not([hidden])")
    for _ in range(4):
        pg.click("[data-add=ceos]")
    names = pg.evaluate("Object.keys(S.design.nodes)")
    print("added:", names)

    plate = lambda n: pg.locator(f"#nodes .node[data-node='{n}'] .plate")
    # 1. type a role, click another device without leaving the field: the role must stay
    plate(names[0]).click()
    pg.fill("#i-role", "")
    pg.type("#i-role", "core")
    plate(names[1]).click()
    print("role kept after clicking away:", pg.evaluate(f"S.design.nodes['{names[0]}'].role"))

    # 2. rename to a series name, click another device right away: rename and role both stick
    plate(names[1]).click()
    pg.fill("#i-name", "iedub01-as01")
    plate(names[2]).click()
    nodes = pg.evaluate("Object.fromEntries(Object.entries(S.design.nodes).map(([k, v]) => [k, v.role]))")
    print("after rename + click away:", nodes)
    print("selected now:", pg.evaluate("[...S.sel]"))

    # 3. rename with Enter shows the role-from-name note
    plate(names[2]).click()
    pg.fill("#i-name", "iedub01-ds01"); pg.press("#i-name", "Enter")
    print("note:", pg.text_content("#i-msg"), "| hint:", pg.text_content("#i-role-hint"))
    plate(names[3]).click()
    pg.fill("#i-name", "iedub01-wr01"); pg.press("#i-name", "Enter")

    # 4. role suggestions carry the meaning
    print("suggestions:", pg.eval_on_selector_all("#roles option", "o => o.slice(0,5).map(x => x.value + ' = ' + x.textContent)"))

    # 5. Arrange orders tiers from the catalogue: wr above core above distribution above access
    pg.click("#arrange")
    ys = pg.evaluate("Object.fromEntries(Object.entries(S.design.nodes).map(([k, v]) => [k, v.ui.y]))")
    print("arranged y:", ys)
    pg.click("#save-design")
    pg.wait_for_function("document.querySelector('#design-msg').textContent.startsWith('Saved')")
    pg.screenshot(path=f"{SHOTS}/inspector-roles.png")
    b.close()
print("page errors:", errors)
