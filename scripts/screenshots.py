"""Capture README screenshots of a running app with headless Edge (Windows) or Chrome.

    uv run python scripts/screenshots.py http://127.0.0.1:8501 docs/screenshots

Drives the browser over the DevTools protocol with the `websockets` package (installed with
Streamlit), so it needs no extra packages. Uses a throwaway browser profile.
"""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

from websockets.asyncio.client import connect

BROWSERS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            "msedge", "google-chrome", "chromium", "chrome"]
PAGES = {
    "home": "/",
    "account": "/account?account=quillstack.example",
    "contacts": "/contacts?company=quillstack.example",
    "sequences": "/sequences?company=quillstack.example",
    "compliance": "/compliance",
    "discovery": "/discovery",
    "call_mode": "/call_mode",
    "analytics": "/analytics",
    "exports": "/exports",
}
PORT = 9333
WIDTH, HEIGHT = 1440, 1600
SETTLE_SECONDS = 10  # Streamlit renders over a websocket; give charts time to draw


def browser() -> str:
    for b in BROWSERS:
        if Path(b).exists() or shutil.which(b):
            return b
    sys.exit("No Edge or Chrome found.")


async def capture(base: str, out: Path) -> None:
    profile = tempfile.mkdtemp(prefix="deel-signal-shots-")
    proc = subprocess.Popen([browser(), "--headless=new", "--disable-gpu", "--hide-scrollbars",
                             "--no-first-run", f"--user-data-dir={profile}",
                             f"--remote-debugging-port={PORT}", f"--window-size={WIDTH},{HEIGHT}",
                             "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        tabs: list[dict[str, Any]] = []
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json") as r:
                    tabs = json.load(r)
                break
            except OSError:
                await asyncio.sleep(0.2)
        page = next(t for t in tabs if t.get("type") == "page")
        ws = await connect(page["webSocketDebuggerUrl"], max_size=1 << 26)
        counter = 0

        async def call(method: str, **params: Any) -> dict[str, Any]:
            nonlocal counter
            counter += 1
            await ws.send(json.dumps({"id": counter, "method": method, "params": params}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == counter:
                    return dict(msg.get("result", {}))

        await call("Emulation.setDeviceMetricsOverride", width=WIDTH, height=HEIGHT,
                   deviceScaleFactor=1, mobile=False)
        await call("Emulation.setEmulatedMedia",
                   features=[{"name": "prefers-color-scheme", "value": "light"}])
        out.mkdir(parents=True, exist_ok=True)
        for name, path in PAGES.items():
            await call("Page.navigate", url=base.rstrip("/") + path)
            await asyncio.sleep(SETTLE_SECONDS)
            shot = await call("Page.captureScreenshot", format="png")
            (out / f"{name}.png").write_bytes(base64.b64decode(shot["data"]))
            print(f"wrote {out / name}.png")
        await ws.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(capture(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8501",
                        Path(sys.argv[2] if len(sys.argv) > 2 else "docs/screenshots")))
