"""
tools/webgl_probe.py - ask THIS machine's QtWebEngine whether WebGL works.

WHY A SCRIPT AND NOT A BROWSER
    The globe would run inside the app's QWebEngineView, on the app's rendering
    flags. A Chrome or a headless browser answers a different question about a
    different engine, and has already misled once here. So the probe builds the
    same QWebEngineView the HUD uses, under the same QTWEBENGINE_CHROMIUM_FLAGS
    that ui.py sets, and reads the answer back out of document.title.

WHY IT READS document.title
    A page cannot be inspected from outside without the bridge, and wiring the
    bridge for a diagnostic would test the bridge as much as the GPU. The title
    is the one channel that exists before any of that, so the probe writes its
    JSON answer there and Python reads it.

READ-ONLY
    Nothing is written, nothing is started, no provider is touched. It opens a
    window for a few seconds and closes it.

USAGE
    python tools/webgl_probe.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

# Import ui FIRST. Its module body sets QTWEBENGINE_CHROMIUM_FLAGS before any
# Qt object exists; importing Qt first would freeze the wrong flag set and the
# probe would measure a configuration the app never uses.
import ui  # noqa: F401,E402  (imported for the flag side effect, on purpose)


def main() -> int:
    from PyQt6.QtCore import QTimer, QUrl
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtWebEngineWidgets import QWebEngineView

    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    print(f"[probe] QTWEBENGINE_CHROMIUM_FLAGS = {flags!r}")

    app = QApplication(sys.argv)
    view = QWebEngineView()
    view.resize(200, 120)
    view.show()

    result: dict = {"state": "no-answer"}

    def on_title(title: str) -> None:
        if not title.startswith("PROBE:"):
            return
        try:
            result.update(json.loads(title[len("PROBE:"):]))
        except Exception as e:  # title was set but unparseable
            result.update({"state": "unparseable", "reason": str(e), "raw": title})
        app.quit()

    view.titleChanged.connect(on_title)

    probe_url = QUrl.fromLocalFile(str(_ROOT / "web_ui" / "_webgl_probe.html"))
    view.load(probe_url)

    # The page sets the title synchronously in a script, so this usually fires
    # within a second. The timeout only exists so a blank page cannot hang the
    # command -- it is the "loaded but blank" branch, stated rather than waited on.
    QTimer.singleShot(8000, app.quit)
    app.exec()

    print("[probe] " + json.dumps(result, indent=2))

    if result.get("state") == "available" and result.get("canDraw"):
        print("[probe] VERDICT: WebGL is available and draws.")
        return 0
    if result.get("state") == "no-answer":
        print("[probe] VERDICT: loaded, but no WebGL answer -- context never came up.")
        return 2
    print(f"[probe] VERDICT: WebGL {result.get('state')} -- {result.get('reason', 'see above')}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
