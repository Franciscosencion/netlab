import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import BASE, SHOTS, launch, stub_terminal, sync_playwright  # noqa: E402

errors, dialogs = [], []
with sync_playwright() as p:
    b = launch(p)
    ctx = b.new_context(viewport={"width": 1440, "height": 860})
    stub_terminal(ctx)
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
    pg.goto(BASE + "/")
    pg.wait_for_load_state("networkidle"); pg.wait_for_timeout(500)
    for name in ("keepme", "dropme"):
        if not pg.is_visible("#new-dialog[open]"):
            pg.click("#new-lab")
        pg.wait_for_selector("#new-dialog[open]")
        pg.fill("#new-name", name); pg.select_option("#new-example", "phase0"); pg.click("#new-create")
        pg.wait_for_function(f"document.querySelector('#lab-select').value === '{name}'")
    print("labs before:", pg.eval_on_selector_all("#lab-select option", "o => o.map(x => x.value)"))
    pg.click("#delete-lab")
    pg.wait_for_function("![...document.querySelectorAll('#lab-select option')].some(o => o.value === 'dropme')")
    print("confirm asked:", dialogs[-1][:40])
    print("labs after:", pg.eval_on_selector_all("#lab-select option", "o => o.map(x => x.value)"),
          "| now open:", pg.input_value("#lab-select"))
    # a deployed lab is refused until destroyed
    pg.click("[data-view=lab]"); pg.click("#deploy")
    pg.wait_for_function("document.querySelector('#deploy').textContent === 'Redeploy'", timeout=30000)
    pg.click("#delete-lab"); pg.wait_for_timeout(300)
    print("deployed refused:", dialogs[-1][:60], "| still listed:",
          "keepme" in pg.eval_on_selector_all("#lab-select option", "o => o.map(x => x.value)"))
    pg.click("#destroy")
    pg.wait_for_function("document.querySelector('#deploy').textContent === 'Deploy'", timeout=30000)
    pg.click("#delete-lab")
    pg.wait_for_selector("#new-dialog[open]")
    print("last lab deleted, New lab opens:", pg.is_visible("#new-dialog[open]"))
    pg.screenshot(path=f"{SHOTS}/labs-after-delete.png")
    b.close()
print("page errors:", errors)
