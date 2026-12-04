import sys
import urllib.request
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
    pg.fill("#new-name", "dc1"); pg.select_option("#new-example", "evpnmh"); pg.click("#new-create")
    pg.wait_for_selector("#nodes .node[data-node=h1]")
    pg.click("[data-view=lab]")
    pg.select_option("#config-mode", "bare")
    pg.click("#deploy")
    pg.wait_for_function("document.querySelector('#lab-state').textContent.startsWith('7 of 7')", timeout=15000)
    print("note:", pg.text_content("#deploy-note"))
    print("inventory link before SSH on:", pg.is_visible("#ansible-inv"))
    pg.click("#ssh-toggle")
    pg.wait_for_selector("#ssh-rows tr")
    pg.wait_for_selector("#ansible-inv", state="visible")
    href = pg.get_attribute("#ansible-inv", "href")
    print("inventory link:", href, "| download name:", pg.get_attribute("#ansible-inv", "download"))
    text = urllib.request.urlopen(BASE + href).read().decode()
    print("inventory starts:", text.splitlines()[0])
    # a long job log scrolls inside its box and never covers the SSH section
    pg.evaluate("""() => { S.job = {...S.job, log: Array.from({length: 300}, (_, i) =>
        `\x1b[1m\u2502 line ${i} \x1b[0m`)}; drawJob(); }""")
    log = pg.locator("#joblog").bounding_box(); ssh = pg.locator(".ssh").bounding_box()
    print("log bottom", round(log["y"] + log["height"]), "<= ssh top", round(ssh["y"]), ":", log["y"] + log["height"] <= ssh["y"])
    print("ansi stripped:", "\x1b" not in pg.text_content("#joblog") and "[1m" not in pg.text_content("#joblog"))
    pg.screenshot(path=f"{SHOTS}/lab-bare.png", full_page=True)
    pg.reload(); pg.wait_for_selector("#nodes .node"); pg.click("[data-view=lab]")
    print("config mode remembered:", pg.input_value("#config-mode"))
    b.close()
print("page errors:", errors)
