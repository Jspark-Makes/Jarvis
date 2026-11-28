# -*- coding: utf-8 -*-
"""Offscreen verification for the Dynamic Island + glass panels.

Renders the island in its three visual modes (compact / expanded /
notification) to PNGs in %TEMP%\\opencode — nothing appears on the real
desktop (QT_QPA_PLATFORM=offscreen).
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["QT_QPA_PLATFORM"] = "offscreen"
# the offscreen QPA plugin does not load system fonts by itself
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtGui import QGuiApplication
from PySide6.QtCore import QTimer  # noqa: E402

import jarvis.ui.nexus.island as island                     # noqa: E402


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    out = os.path.join(os.environ.get("TEMP", "."), "opencode")
    os.makedirs(out, exist_ok=True)

    def snapshot(shell: island.IslandShell, path: str) -> str:
        img = shell._view.grabWindow()
        full = os.path.join(out, path)
        img.save(full)
        return full

    calls: list = []

    def call(method, payload, done):
        calls.append(method)
        if method == "settings.getPrefs":
            done(method, {"ok": True, "user_name": "GURU",
                          "assistant_name": "JARVIS"})
        elif method == "agents":
            done(method, {"ok": True, "agents": [
                {"id": "scout", "name": "SCOUT", "state": "active"},
                {"id": "librarian", "name": "LIBRARIAN", "state": "idle"}]})
        elif method == "telemetry":
            done(method, {"ok": True, "telemetry": {
                "cpu": 17.2, "ram_pct": 61.0, "ram_used": 4.7,
                "ram_total": 7.7, "net_down": 0.4, "net_up": 0.1}})
        elif method == "ui.plugins":
            done(method, {"ok": True, "plugins":
                          [{"name": "prime_video"}, {"name": "globe_manager"}]})
        elif method == "flights.status":
            done(method, {"ok": True, "running": False, "count": 0})
        else:
            done(method, {"ok": False, "error": f"{method} not stubbed"})

    shell = island.IslandShell(api=type("A", (), {"submit": staticmethod(call)})())
    shell.show()

    stages: list = []

    def step(done_probe=1):
        app.processEvents()
        return done_probe

    # let the engine build
    for _ in range(30):
        app.processEvents()

    status = shell._view.status()
    print("view status:", status)
    if str(status) == "Status.Error":
        for e in shell._view.errors()[:8]:
            print(" QML:", e.toString())

    # compact pill
    p1 = snapshot(shell, "island-compact.png")
    print("saved", p1)

    # force some live-looking state for the capture
    shell.handle_event("state", {"state": "LISTENING"})
    shell.handle_event("log", {"text": "Mic started"})
    shell.handle_event("audio", {"level": 0.72})
    for _ in range(8):
        app.processEvents()

    # expand: now uses the real animGeometry morph animation
    import time as _time
    shell.expand()
    spin = 0
    while not shell.bridge.expanded and spin < 400:
        app.processEvents()
        _time.sleep(0.005)
        spin += 1
    p2 = snapshot(shell, "island-expanded.png")
    print("saved", p2, "expanded=", shell.bridge.expanded, "pumps", spin,
          "size", shell._view.width(), "x", shell._view.height())

    # panels (open + render); windows live offscreen
    import traceback
    from jarvis.ui.nexus import panels as P
    reg = {}
    for kind in ("chat", "agents", "system", "flights"):
        try:
            panel = P.open_panel(kind, shell._view.geometry(), reg,
                                 call=shell._panel_call)
            if panel is not None:
                reg[kind] = panel
            print(f"panel {kind}:", type(panel).__name__ if panel else None,
                  "status", panel.status())
        except Exception:
            traceback.print_exc()
    for _ in range(80):
        app.processEvents()
        _time.sleep(0.005)
    print("panel calls:", calls)
    for kind, panel in reg.items():
        img = panel.grabWindow()
        full = os.path.join(out, f"panel-{kind}.png")
        img.save(full)
        print("saved", full)

    # notification mode
    shell.handle_event("confirm.show",
                       {"title": "Approval required",
                        "detail": "Delete 1.2 GB in C:\\Downloads?"})
    for _ in range(300):
        app.processEvents()
        _time.sleep(0.005)
    p3 = snapshot(shell, "island-notification.png")
    print("saved", p3, "notif=", shell.bridge.notifActive,
          "title=", shell.bridge.notifTitle)
    # probe the QML-side bindings directly
    root_obj = shell._view.rootObject()
    def find(o, name):
        if o is None:
            return None
        if o.objectName() == name:
            return o
        for c in o.childItems():
            got = find(c, name)
            if got is not None:
                return got
        return None
    surf = find(root_obj, "notifSurf")
    print("notifSurf opacity:", surf.opacity() if surf else "??",
          "visible:", surf.isVisible() if surf else "?",
          "root alerting:",
          root_obj.property("alerting") if root_obj else "?")

    shell.close()
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
