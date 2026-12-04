import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
from stubs import FIT_STUB, WS_STUB, XTERM_STUB  # noqa: E402

BASE = os.environ.get("NETLAB_URL", "http://127.0.0.1:8099")
SHOTS = Path(os.environ.get("NETLAB_SHOTS", "/tmp/netlab-shots")); SHOTS.mkdir(parents=True, exist_ok=True)
CHROME = os.environ.get("NETLAB_CHROME")  # path to Chrome; default: Playwright's Chromium


def launch(p):
    kw = {"args": ["--no-sandbox"]}
    if CHROME:
        kw["executable_path"] = CHROME
    return p.chromium.launch(**kw)


def stub_terminal(ctx, xterm=XTERM_STUB):
    ctx.add_init_script(WS_STUB)
    ctx.route("**/@xterm/xterm@*/lib/xterm.min.js", lambda r: r.fulfill(body=xterm, content_type="text/javascript"))
    ctx.route("**/@xterm/addon-fit@*/lib/addon-fit.min.js", lambda r: r.fulfill(body=FIT_STUB, content_type="text/javascript"))
    ctx.route("**/@xterm/xterm@*/css/xterm.min.css", lambda r: r.fulfill(body="", content_type="text/css"))
