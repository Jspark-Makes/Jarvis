# -*- coding: utf-8 -*-
"""Floating tool panels for the JARVIS Dynamic Island.

Each panel is a small frameless, always-on-top QML glass window (same black
+ cyan design language as the pill) pinned next to the island. Every panel
talks to the REAL backend through ``NexusAPI.submit`` — chat replays the
Gemini chat, agents list the live process scan, flights stream live OpenSky
records, system shows psutil telemetry, tools lists the plugin registry.
No fake rows, no simulated replies.

Closed by ``Esc`` or the ✕ button. One panel per kind (re-activated if
already open). Panels are QML windows (not widgets) so they render and scan
identically to the island — and can be verified offscreen.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (QEvent, QObject, QSettings, Qt, QTimer, QUrl,
                            Signal, Property, Slot)
from PySide6.QtGui import QColor, QIcon
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickView

from pathlib import Path

BASE = Path(__file__).resolve().parent
PANEL_QML = BASE / "panel.qml"

PANEL_W, PANEL_H = 430, 330


class PanelBridge(QObject):
    """Per-panel state + actions; QML reads the properties, calls the slots."""

    edited = Signal()                 # rows / meters / status changed

    def __init__(self, kind: str, call: Callable) -> None:
        super().__init__()
        self.panel_kind = kind
        self._call = call
        self._drag = None
        self._origin = (0, 0)
        self._accent = "#00E5FF"
        self._rows: list = []
        self._meters: list = []
        self._status = ""
        self._tip = ""
        self._toggle_label = ""
        self._toggle_active = False

    # -- state -------------------------------------------------------------
    def set_accent(self, v: str) -> None:
        if v:
            self._accent = str(v)
            self.edited.emit()

    # -- QML properties -----------------------------------------------------
    @Property(str, notify=edited)
    def accent(self):                                        # noqa: N802
        return self._accent

    @Property(str, notify=edited)
    def title(self):                                         # noqa: N802
        return {"chat": "AI CHAT · GEMINI", "agents": "AI AGENTS",
                "flights": "FLIGHT TRACKER · OPENSKY",
                "system": "SYSTEM MONITOR", "tools": "TOOLS",
                "gestures": "HAND GESTURES"}[
            self.kind] if self.kind in ("chat", "agents", "flights",
                                        "system", "tools", "gestures") else "JARVIS"

    @Property(str, notify=edited)
    def kind(self):                                          # noqa: N802
        return self.panel_kind

    @Property(list, notify=edited)
    def rows(self):                                          # noqa: N802
        return self._rows

    @Property(list, notify=edited)
    def meters(self):                                        # noqa: N802
        return self._meters

    @Property(str, notify=edited)
    def statusLine(self):                                    # noqa: N802
        return self._status

    @Property(str, notify=edited)
    def tip(self):                                           # noqa: N802
        return self._tip

    @Property(str, notify=edited)
    def toggleLabel(self):                                   # noqa: N802
        return self._toggle_label

    @Property(bool, notify=edited)
    def toggleActive(self):                                  # noqa: N802
        return self._toggle_active

    @Property(bool, notify=edited)
    def closeHover(self):                                    # noqa: N802
        return False

    # -- QML slots ----------------------------------------------------------
    @Slot()
    def close(self) -> None:
        try:
            self._win.close()
        except Exception:
            pass

    @Slot(float, float)
    def dragFrom(self, x: float, y: float) -> None:          # noqa: N802
        self._drag = (x, y)
        if self._win is not None:
            self._origin = (self._win.x(), self._win.y())

    @Slot(float, float)
    def dragTo(self, x: float, y: float) -> None:            # noqa: N802
        try:
            d = self._drag
            if d is None or self._win is None:
                return
            self._win.setPosition(self._origin[0] + int(x - d[0]),
                                  self._origin[1] + int(y - d[1]))
        except Exception:
            pass

    @Slot(str)
    def sendChat(self, text: str) -> None:                   # noqa: N802
        t = str(text or "").strip()
        if not t:
            return
        self._ask("chat.send", {"text": t})

    @Slot()
    def stopChat(self) -> None:                              # noqa: N802
        self._ask("chat.stop", {})

    @Slot()
    def toggle(self) -> None:
        if self.kind == "flights":
            self._ask("flights.toggle",
                      {"enabled": not bool(self._running)})

    def _publish(self) -> None:
        self.edited.emit()

    def _ask(self, method: str, payload: dict | None = None) -> None:
        payload = payload or {}

        def done(m, result):                                 # noqa: ANN001
            try:
                self.handle_result(m, result)
            except Exception as exc:                         # noqa: BLE001
                self._status = f"error: {exc}"
                self._publish()

        try:
            self._call(method, payload, done)
        except Exception as exc:                             # noqa: BLE001
            self._status = f"error: {exc}"
            self._publish()

    def handle_result(self, method: str, result: dict) -> None:
        pass

    # -- live flights event (island shell forwards) --------------------------
    def ingest_flight_evt(self, data: dict) -> None:
        craft = (data or {}).get("aircraft") or []
        rows = []
        for a in craft[:12]:
            alt = f"FL{a['alt_ft']}" if a.get("alt_ft") else "GND"
            spd = f"{a['kts']} kt" if a.get("kts") else "—"
            hdg = f"  ↗{a['hdg']}°" if a.get("hdg") else ""
            rows.append({"icon": "✈", "main": str(a.get("callsign") or
                                                  a.get("icao24") or "?"),
                         "sub": f"{alt} · {spd}{hdg}"})
        if craft:
            self._rows = rows
            self._status = (f"LIVE SWEEP · {len(craft)} AIRCRAFT SEEN")
            self._publish()


# ---------------------------------------------------------------- concrete
class ChatBridge(PanelBridge):

    def __init__(self, call: Callable) -> None:
        super().__init__("chat", call)
        self._tip = "LOCAL OLLAMA · CLOUD GEMINI FALLBACK · replies are real"
        self.asked_clear = False
        self._ask("chat.clear")

    def _ask(self, method: str, payload: dict | None = None) -> None:
        if method == "chat.send":
            txt = payload.get("text", "")
            self._rows = list(self._rows) + [
                {"role": "you", "main": txt, "icon": "▸", "tone": "#a8c8e8"},
                {"role": "jarvis", "main": "…", "icon": "", "tone": "#6d7d8c"}]
            self._publish()
        super()._ask(method, payload)

    def handle_result(self, method: str, result: dict) -> None:
        if method == "chat.send":
            rows = [r for r in self._rows if r.get("main") != "…"]
            if result.get("ok"):
                rows.append({"role": "jarvis",
                             "main": result.get("reply", ""),
                             "icon": "◆", "tone": "#F3F8FC"})
            else:
                rows.append({"role": "jarvis",
                             "main": f"— {result.get('error') or 'chat failed'}",
                             "icon": "!", "tone": "#ffc2cb"})
            self._rows = rows
            self._publish()
        elif method == "chat.clear":
            if self.asked_clear:
                self._rows = []
                self._publish()
            else:
                self.asked_clear = True     # prime: history starts empty


class AgentsBridge(PanelBridge):

    def __init__(self, call: Callable) -> None:
        super().__init__("agents", call)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(5000)
        self.refresh()

    def refresh(self) -> None:
        self._ask("agents")

    def handle_result(self, method: str, result: dict) -> None:
        if method != "agents":
            return
        if not result.get("ok"):
            self._rows = []
            self._status = result.get("error") or "process scan failed"
        else:
            agents = result.get("agents") or []
            self._rows = [{
                "icon": "●",
                "main": str(a.get("name") or a.get("id") or "?"),
                "sub": str(a.get("state") or "").upper(),
                "tone": "#00E5FF" if a.get("state") != "idle" else "#8495a8",
            } for a in agents]
            self._status = (f"{len(agents)} DETECTED BY PROCESS SCAN") \
                if agents else "NO RUNNING AGENTS RIGHT NOW"
        self._publish()


class FlightsBridge(PanelBridge):

    def __init__(self, call: Callable) -> None:
        super().__init__("flights", call)
        self._running = False
        self._tip = ("OpenSky STATE VECTORS ONLY — position, callsign, "
                     "altitude, speed, heading. This feed carries no routes; "
                     "operators shown as (likely).")
        self.refresh()

    def refresh(self) -> None:
        self._ask("flights.status")

    def handle_result(self, method: str, result: dict) -> None:
        if method not in ("flights.status", "flights.toggle"):
            return
        self._running = bool(result.get("running"))
        count = int(result.get("count") or 0)
        cap = str(result.get("caption") or "")
        if result.get("ok") is False:
            self._status = f"OpenSky: {result.get('error') or 'unavailable'}"
            self._rows = []
            self._toggle_label = "ENABLE"
            self._toggle_active = False
        else:
            self._status = (f"{count} AIRCRAFT · "
                            f"{'LIVE' if self._running else 'OFFLINE'}"
                            + (f" · {cap}" if cap else ""))
            self._toggle_label = "STOP FEED" if self._running else "ENABLE FEED"
            self._toggle_active = self._running
        self._publish()


class SystemBridge(PanelBridge):

    def __init__(self, call: Callable) -> None:
        super().__init__("system", call)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(4000)
        self.refresh()

    def refresh(self) -> None:
        self._ask("telemetry")

    def handle_result(self, method: str, result: dict) -> None:
        tel = result.get("telemetry") or {}
        if not tel:
            self._rows = [{"icon": "!", "main":
                           result.get("error") or "telemetry unavailable"}]
            self._publish()
            return
        self._meters = []
        self._meters.append({"name": "CPU", "pct": tel.get("cpu") or 0,
                             "sub": f"{tel.get('cpu')}%"})
        ram = tel.get("ram_pct")
        if ram is not None:
            self._meters.append({"name": "RAM", "pct": ram,
                                 "sub": (f"{tel.get('ram_used')} / "
                                         f"{tel.get('ram_total')} GB")})
        net = tel.get("net_down")
        if net is not None:
            self._meters.append({"name": "NET",
                                 "pct": min(100, net * 10),
                                 "sub": (f"↓{net} MB/s ↑"
                                         f"{tel.get('net_up')} MB/s")})
        bat = tel.get("battery")
        if isinstance(bat, dict) and bat.get("pct") is not None:
            self._meters.append({"name": "BATTERY", "pct": bat.get("pct"),
                                 "sub": ("plugged" if bat.get("plugged")
                                         else "on battery")})
        temp = tel.get("temp_c")
        if temp:
            self._meters.append({"name": "TEMP", "pct": min(100, temp),
                                 "sub": f"{temp}°C"})
        self._publish()


class ToolsBridge(PanelBridge):

    def __init__(self, call: Callable) -> None:
        super().__init__("tools", call)
        self.refresh()

    def refresh(self) -> None:
        self._ask("ui.plugins")

    def handle_result(self, method: str, result: dict) -> None:
        if method != "ui.plugins":
            return
        plugins = result.get("plugins") or []
        self._status = f"{len(plugins)} REGISTERED"
        self._rows = [{
            "icon": "·",
            "main": str(pl.get("name") if isinstance(pl, dict) else pl),
        } for pl in plugins[:20]]
        self._tip = "FULL TOOL MANAGER LIVES IN THE JARVIS WINDOW"
        self._publish()


class GestureBridge(PanelBridge):
    """Panel for the existing opt-in webcam gesture controller."""

    def __init__(self, call: Callable, controller=None) -> None:
        super().__init__("gestures", call)
        self._controller = controller
        self._tip = "Camera stays off until you enable it. Frames are processed in memory, never saved."
        if controller is not None:
            controller.gestures.statusChanged.connect(self.on_status)
        self.refresh()

    @Slot(str)
    def on_status(self, _status: str) -> None:
        self.refresh()

    def refresh(self) -> None:
        gestures = getattr(self._controller, "gestures", None)
        if gestures is None:
            self._status = "Gesture control is unavailable in this session."
            self._toggle_label = ""
            self._rows = []
        else:
            available, detail = gestures.availability()
            starting = bool(getattr(gestures, "starting", False))
            stopping = bool(getattr(gestures, "stopping", False))
            self._toggle_active = bool(gestures.active or starting)
            # Keep the control visible in packaged builds even if a runtime
            # dependency is missing; pressing it shows the setup guidance.
            self._toggle_label = ("STOP CAMERA" if gestures.active or starting else
                                  "ENABLE CAMERA" if available else "CHECK SETUP")
            self._status = ("Camera active · hand tracking running" if gestures.active else
                            "Starting camera…" if starting else
                            "Stopping camera…" if stopping else
                            getattr(gestures, "last_error", "") or detail)
            self._rows = ([{"icon": "✋", "main": name}
                           for name in ("Open palm", "Pinch", "Point", "Swipe", "Thumbs up")]
                          if available else [])
        self._publish()

    @Slot()
    def toggle(self) -> None:
        controller = self._controller
        if controller is None:
            self.refresh()
            return
        if (controller.gestures.active or
                getattr(controller.gestures, "starting", False)):
            controller.gestures.stop()
            controller.camera_indicator.hide()
        else:
            controller._enable_gestures()  # includes availability and explicit consent
        self.refresh()


_BRIDGES = {"chat": ChatBridge, "agents": AgentsBridge,
            "flights": FlightsBridge, "system": SystemBridge,
            "tools": ToolsBridge}


# ------------------------------------------------------------------ window
class PanelView(QQuickView):
    def __init__(self) -> None:
        super().__init__()
        self.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
        fmt = self.format()
        fmt.setAlphaBufferSize(8)
        self.setFormat(fmt)
        self.setFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                      | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.setColor(QColor(0, 0, 0, 0))
        self.setTitle("JARVIS")

    def event(self, e: QEvent) -> bool:                      # noqa: D102
        if e.type() == QEvent.KeyPress and e.key() == Qt.Key_Escape:
            self.close()
            return True
        return super().event(e)


def open_panel(kind: str, anchor, registry: dict, call: Callable,
               gesture_controller=None):
    """Create/raise one panel of `kind`. Returns None for unknown kinds."""
    builder = _BRIDGES.get(kind)
    if builder is None and kind != "gestures":
        return None
    existing = registry.get(kind)
    if existing is not None:
        try:
            if existing.isVisible():
                existing.raise_()
                existing.requestActivate()
                return existing
            existing.close()
        except Exception:
            pass
        registry.pop(kind, None)

    bridge = (GestureBridge(call, gesture_controller) if kind == "gestures"
              else builder(call))
    view = PanelView()
    view.rootContext().setContextProperty("pv", bridge)
    view.setSource(QUrl.fromLocalFile(str(PANEL_QML)))
    if view.status() == QQmlComponent.Error:
        errors = "; ".join(e.toString() for e in view.errors()[:4])
        raise RuntimeError(f"panel.qml failed to load: {errors}")
    view.resize(PANEL_W, PANEL_H)
    view.setPosition(anchor.x() + 130, anchor.y() + anchor.height() + 12)
    bridge._win = view
    view.show()
    view.raise_()
    view.panel_bridge = bridge
    return view
