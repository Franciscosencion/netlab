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
    pg.screenshot(path=f"{SHOTS}/lab-bare.png")
    pg.reload(); pg.wait_for_selector("#nodes .node"); pg.click("[data-view=lab]")
    print("config mode remembered:", pg.input_value("#config-mode"))
    b.close()
print("page errors:", errors)
