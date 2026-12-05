import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import BASE, SHOTS, launch, stub_terminal, sync_playwright  # noqa: E402

errors = []
with sync_playwright() as p:
    b = launch(p)
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, permissions=["clipboard-read", "clipboard-write"])
    stub_terminal(ctx)
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.wait_for_selector("#new-dialog[open]")
    pg.fill("#new-name", "cork"); pg.select_option("#new-example", "branch-ieork01"); pg.click("#new-create")
    pg.wait_for_selector("#nodes .node[data-node=ieork01-wr01]")
    pg.click("[data-view=intent]")
    pg.click("#intent-help-btn")
    pg.wait_for_selector("#help[open] .help-nav")
    pg.wait_for_timeout(300)
    print("opened at:", pg.text_content(".help-nav a.on"))
    top = pg.evaluate("""() => { const b = document.querySelector('.help-body'), s = document.querySelector('#h-branch');
        return Math.round(s.getBoundingClientRect().top - b.getBoundingClientRect().top); }""")
    print("branch section at top of the pane:", abs(top) < 30)
    pg.screenshot(path=f"{SHOTS}/intent-help-branch.png")
    pg.click("#h-branch pre[data-example] .copy")
    copied = pg.evaluate("navigator.clipboard.readText()")
    print("copied design line:", [l for l in copied.splitlines() if "design:" in l], "| button text kept out:", "Copy" not in copied)
    pg.click(".help-nav a[href='#h-campus']"); pg.wait_for_timeout(200)
    print("nav to campus:", pg.text_content(".help-nav a.on"))
    pg.click("#help-close")
    print("closed:", not pg.is_visible("#help"))
    pg.focus("#intent-text"); pg.keyboard.press("F1")
    pg.wait_for_selector("#help[open]")
    print("F1 opens it:", pg.is_visible("#help"))
    pg.evaluate("document.documentElement.dataset.theme = 'charcoal'")
    pg.screenshot(path=f"{SHOTS}/intent-help-charcoal.png")
    pg.keyboard.press("Escape")
    print("Escape closes:", not pg.is_visible("#help"))
    pg.evaluate("document.documentElement.dataset.theme = 'light'")
    # every tab: F1 (and the Guide button) opens that tab's own guide
    for tab, title in (("design", "Design guide"), ("render", "Configs guide"), ("lab", "Lab guide"),
                       ("topology", "Topology guide")):
        pg.click(f"[data-view={tab}]")
        pg.mouse.click(5, 300) if tab != "topology" else None
        pg.keyboard.press("F1")
        pg.wait_for_selector("#help[open] .help-nav")
        pg.wait_for_timeout(150)
        print(f"{tab}:", pg.text_content("#help-title"), "| first section on:", pg.text_content(".help-nav a.on"))
        pg.screenshot(path=f"{SHOTS}/guide-{tab}.png")
        pg.click("#help-close")
    pg.click("[data-view=lab]"); pg.click("#help-btn"); pg.wait_for_selector("#help[open]")
    print("Guide button on Lab:", pg.text_content("#help-title"))
    b.close()
print("page errors:", errors)
