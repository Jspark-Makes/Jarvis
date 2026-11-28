# -*- coding: utf-8 -*-
"""Neo NEXUS — PySide6 shell + bridge.

Replaces the old PyQt6 HUD (`ui.py` + `web_ui/index.html`) as the main window.
The interface itself lives in `index.html` (single file, dark glass aesthetic);
Qt provides the native window, the embedded browser, the QWebChannel bridge and
the small native bits the page cannot do (camera stream, bring-to-front).

Thread rules
    *  Qt window  = GUI thread only.   * Bridge slots  = invoked on it.
    *  API worker = pool threads; they only ever *emit* signals, which Qt
       marshals across threads automatically. Nothing on the page ever blocks
       the GUI: a slow Gemini call or OpenSky request is a HTTP round trip in a
       worker, while the HUD keeps animating.

`NexusUI` is the drop-in replacement for old `JarvisUI`: main.py keeps calling
`self.ui.on_text_command`, `self.ui.write_log(...)` and so on, unchanged.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

# Keep Chromium compositing on the CPU for stability on Windows 11 with the
# Ryzen iGPU, but retain WebGL through SwiftShader for the lazy-loaded 3D viewer.
# `--disable-gpu` prevents Three.js from creating any WebGL context.
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS",
                      "--no-sandbox --disable-gpu-sandbox "
                      "--disable-dev-shm-usage --enable-unsafe-swiftshader "
                      "--use-gl=angle --use-angle=swiftshader "
                      "--disable-gpu-compositing "
                      "--log-level=3")

# Qt Quick gets its OWN software backend. This is not the Chromium flag above -
# without it, the Dynamic Island's QQuickView cannot create a graphics surface
# ("Invalid format string" from QRhi) and the Win+J summon wedges the GUI
# thread permanently: show() returns, then the event loop never runs another
# callback and Windows reports "Not responding".
#
# Measured (pythonw, real hotkey thread, three presses):
#   default             -> island never builds; the first press hangs the app
#   QT_QUICK_BACKEND=software -> builds, summons, hides; loop stays responsive
#
# Qt Quick's software renderer is independent of WebEngine's SwiftShader path.
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6.QtCore import QObject, QRect, QSettings, QUrl, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (QBrush, QColor, QIcon, QPainter, QPainterPath,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QMainWindow, QMenu, QMessageBox,
                               QSystemTrayIcon)
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineSettings

# Known-benign console noise on this machine's configuration. Everything else
# still prints; these three only ever mean "the software/offscreen fallback is
# active", never an app failure:
#   * GPUInfo …            — WebEngine GPU info after --disable-gpu
#   * QFontDatabase …      — offscreen QPA has no font directory
#   * SetProcessDpiAwarenessContext / qt.conf — DPI already set by the host
_BENIGN_MESSAGES = ("GPUInfo not initialized",
                    "QFontDatabase: Cannot find font directory",
                    "SetProcessDpiAwarenessContext",
                    "--use-gl=angle is set with unsupported SceneGraph Backend",
                    "qt.conf (https://doc.qt.io/qt-6/highdpi.html")


class TrayManager(QObject):
    """One native tray icon and the desktop lifecycle actions."""

    def __init__(self, window: "NexusWindow") -> None:
        super().__init__(window)
        self.window = window
        self.status = "CHECKING CONNECTION"
        self._icon = QSystemTrayIcon(self)
        self._icon.setIcon(self._draw_icon("#8495a8"))
        self._icon.activated.connect(self._activated)
        self._menu = QMenu()
        self._menu.addSection("Neo")
        self.show_action = self._menu.addAction("Show Companion", self._show_companion)
        self.hide_action = self._menu.addAction("Hide Companion", self._hide_companion)
        self.open_action = self._menu.addAction("Open Assistant", self._open_assistant)
        self.dashboard_action = self._menu.addAction("Open Dashboard", self._open_dashboard)
        self._menu.addSeparator()
        self.enable_action = self._menu.addAction("Enable Companion", self._enable_companion)
        self.disable_action = self._menu.addAction("Disable Companion", self._disable_companion)
        self.pause_action = self._menu.addAction("Pause Animations", self._pause_animations)
        self.resume_action = self._menu.addAction("Resume Animations", self._resume_animations)
        self._menu.addSeparator()
        self.status_action = self._menu.addAction("AI Provider Status")
        self.status_action.triggered.connect(self._show_status)
        self._menu.addAction("Settings", self._open_settings)
        self._menu.addAction("Restart Interface", self._restart_interface)
        self._menu.addSeparator()
        self._menu.addAction("Exit Neo", self._exit)
        self._icon.setContextMenu(self._menu)
        self._icon.setToolTip("Neo · Checking connection")
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._icon.show()
        self._refresh_actions()

    @staticmethod
    def _draw_icon(color: str) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor("#07121a")))
        painter.drawEllipse(2, 2, 28, 28)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(color), 2.2))
        painter.drawEllipse(3, 3, 26, 26)
        path = QPainterPath()
        path.moveTo(20, 9)
        path.lineTo(13, 9)
        path.cubicTo(8, 9, 8, 16, 13, 16)
        path.lineTo(18, 16)
        path.cubicTo(23, 16, 23, 23, 18, 23)
        path.lineTo(11, 23)
        painter.setPen(QPen(QColor(color), 2.5, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)
        painter.end()
        return QIcon(pixmap)

    def set_status(self, status: str, working: bool = False) -> None:
        self.status = str(status or "NO AI PROVIDER AVAILABLE")
        if working:
            color = "#ffb454"
        elif self.status.startswith("ONLINE"):
            color = "#3fe7ff"
        elif "ERROR" in self.status or self.status.startswith("NO AI"):
            color = "#ff6577"
        else:
            color = "#8495a8"
        self._icon.setIcon(self._draw_icon(color))
        self._icon.setToolTip(f"Neo · {self.status}")
        self.status_action.setText(f"AI Provider Status · {self.status}")

    def _refresh_actions(self) -> None:
        floating = self.window._floating
        enabled = bool(floating._enabled)
        self.enable_action.setVisible(not enabled)
        self.disable_action.setVisible(enabled)
        paused = bool(floating.animations.paused)
        self.pause_action.setVisible(not paused)
        self.resume_action.setVisible(paused)

    def _activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self._open_assistant()

    def _show_companion(self) -> None:
        self.window._floating.show()
        self.window._floating.set_companion_state(0)

    def _hide_companion(self) -> None:
        self.window._floating.hide()

    def _open_assistant(self) -> None:
        self.window._floating.show()
        self.window._floating.set_companion_state(2)
        self.window._bring()

    def _open_dashboard(self) -> None:
        self.window._bring()

    def _enable_companion(self) -> None:
        self.window._floating.set_enabled(True)
        self._refresh_actions()

    def _disable_companion(self) -> None:
        self.window._floating.set_enabled(False)
        self._refresh_actions()

    def _set_animations_paused(self, paused: bool) -> None:
        from jarvis.ui import settings
        result = settings.handle("setDesktop", {"animations_paused": paused})
        if not result.get("ok"):
            self.window._push("log", {"text": result.get("error", "Could not change animations.")})
            return
        self.window._push("desktop.preferences",
                         settings.get_desktop_preferences())
        self._refresh_actions()

    def _pause_animations(self) -> None:
        self._set_animations_paused(True)

    def _resume_animations(self) -> None:
        self._set_animations_paused(False)

    def _show_status(self) -> None:
        QMessageBox.information(self.window, "Neo AI Provider",
                                self.status, QMessageBox.StandardButton.Ok)

    def _open_settings(self) -> None:
        self.window._bring("settings")

    def _restart_interface(self) -> None:
        self.window._bring()
        self.window.view.reload()

    def _exit(self) -> None:
        self.window.request_exit()


def _install_console_filter() -> None:
    """Drop the three known-benign Qt warnings; forward the rest to stderr."""
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler

    def handler(mode, _context, message):                    # noqa: ANN001
        if any(b in message for b in _BENIGN_MESSAGES):
            return
        tag = {QtMsgType.QtWarningMsg: "warning: ",
               QtMsgType.QtCriticalMsg: "critical: ",
               QtMsgType.QtFatalMsg: "fatal: "}.get(mode, "")
        try:
            sys.stderr.write(tag + str(message) + "\n")
        except Exception:
            pass
        if mode in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            try:
                from core.selfcheck.monitor import record_error
                record_error(str(message), component="qt",
                             category="ui", severity="high")
            except Exception:
                pass

    qInstallMessageHandler(handler)

BASE = Path(__file__).resolve().parent
INDEX = BASE / "index.html"


# --------------------------------------------------------------------------- bridge
class NexusBridge(QObject):
    """One object visible to the page as `qt.webChannelTransport -> objects.nexus`."""

    resp = Signal(str)                      # {"req","method","data"}
    evt = Signal(str)                       # {"type","data"} live pushes

    def __init__(self, api) -> None:
        super().__init__()
        self._api = api

    @Slot(str, result=str)
    def call(self, envelope: str) -> str:
        """Page -> Python. Envelope: {"req","method","data"}.

        Returns the req id immediately; the answer arrives on ``resp`` from a
        worker thread. Requests therefore never block the GUI thread.
        """
        try:
            env = json.loads(envelope) if envelope else {}
        except Exception:
            env = {}
        req = str(env.get("req") or "")
        method = str(env.get("method") or "")
        payload = env.get("data") if isinstance(env.get("data"), dict) else {}
        if method.startswith("ui."):
            # Synchronous facade calls (fast, no IO). Still answered on `resp`
            # so the page has a single code path for every request.
            self._deliver(req, method, self._ui_call(method, payload))
            return req
        if not method:
            self._deliver(req, "invalid", {"ok": False, "error": "empty method"})
            return req
        self._api.submit(method, payload, lambda m, r, rq=req: self._deliver(rq, m, r))
        return req

    def _ui_call(self, method: str, payload: dict) -> dict:
        host = getattr(self, "host", None)
        if host is None:
            return {"ok": False, "error": "UI not ready"}
        try:
            if method == "ui.text":
                host.notify_text_command(str(payload.get("text") or ""), "text")
                return {"ok": True}
            if method == "ui.remote":
                host.notify_remote(str(payload.get("cmd") or ""))
                return {"ok": True}
            if method == "ui.interrupt":
                host.notify_interrupt()
                return {"ok": True}
            if method == "ui.speak":
                return {"ok": host.notify_speak(str(payload.get("text") or ""))}
            if method == "ui.voice":
                host.notify_voice_change(str(payload.get("voice") or ""))
                return {"ok": True}
            if method == "ui.audioDevices":
                host.notify_audio_device_change(payload)
                return {"ok": True}
            if method == "ui.plugins":
                return {"ok": True, "plugins": host.plugins_for_ui()}
            if method == "ui.mute":
                host.muted = not host.muted
                return {"ok": True, "muted": host.muted}
            return {"ok": False, "error": f"Unknown UI call: {method}"}
        except Exception as exc:                          # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def _deliver(self, req: str, method: str, data: dict) -> None:
        self.resp.emit(json.dumps(
            {"req": req, "method": method, "data": data}, ensure_ascii=False))

    def push(self, etype: str, data) -> None:
        self.evt.emit(json.dumps({"type": etype, "data": data}, ensure_ascii=False))


# --------------------------------------------------------------------------- camera
class CameraThread(threading.Thread):
    """Webcam grabber. Pushes JPEG frames; stops when ``running`` flips false."""

    def __init__(self, on_frame: Callable[[str], None], on_error: Callable[[str], None]) -> None:
        super().__init__(daemon=True, name="nexus-camera")
        self.on_frame = on_frame
        self.on_error = on_error
        self.running = True

    def run(self) -> None:                                   # noqa: D102
        try:
            import cv2
            cam = cv2.VideoCapture(0)
            if not cam.isOpened():
                self.on_error("No camera found")
                return
            ok, frame = cam.read()
            deadline = time.time() + 60.0
            while self.running:
                ok, frame = cam.read()
                if not ok:
                    self.on_error("Camera stream ended")
                    break
                small = cv2.resize(frame, (640, 360))
                good, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])
                if good:
                    try:
                        self.on_frame(base64.b64encode(buf).decode("ascii"))
                    except Exception:
                        break
                time.sleep(0.09)
                if time.time() > deadline:               # nobody watching → stop
                    break
            cam.release()
        except Exception as exc:                          # noqa: BLE001
            try:
                self.on_error(f"Camera error: {exc}")
            except Exception:
                pass


# ------------------------------------------------------------------------ window
class NexusWindow(QMainWindow):
    stateSig = Signal(str)
    logSig = Signal(str)
    audioSig = Signal(float)
    contentSig = Signal(str, str)
    panelSig = Signal(str)
    confirmSig = Signal(str, str)
    confirmHideSig = Signal()
    playerSig = Signal(str, str, object)
    briefSig = Signal(object)
    cameraSig = Signal(object)
    floatingSig = Signal()
    phoneSig = Signal(bool)
    devicesSig = Signal()
    reconfigSig = Signal()
    evalSig = Signal(str)
    bringSig = Signal()
    closeSig = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._muted = False
        self._ready = True
        self._shutdown_requested = False
        self._page_loaded = False
        self.on_exit: Optional[Callable] = None
        self._close_behavior = "companion"
        self._tray: TrayManager | None = None
        self._pending_workspace_page: str | None = None
        self._current_file: Optional[str] = None
        self._cam: Optional[CameraThread] = None
        self._push_events: list = []            # queued until the page is ready

        self.setWindowTitle("Neo NEXUS")
        self._window_settings = QSettings("JarvisNexus", "workspace")
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen else QRect(0, 0, 1280, 720)
        self.setMinimumSize(min(720, available.width()),
                            min(480, available.height()))
        saved = self._window_settings.value("geometry")
        if isinstance(saved, QRect) and any(
                item.availableGeometry().contains(saved)
                for item in QApplication.screens()):
            self.setGeometry(saved)
        else:
            width = min(1024, max(self.minimumWidth(), available.width() - 80))
            height = min(720, max(self.minimumHeight(), available.height() - 80))
            self.setGeometry(
                available.x() + (available.width() - width) // 2,
                available.y() + (available.height() - height) // 2,
                width, height)
        try:
            self.setWindowIcon(QIcon(str(BASE / "assets" / "nexus.png")))
        except Exception:
            pass
        self._dark_titlebar()

        self.view = QWebEngineView(self)
        self.setCentralWidget(self.view)

        self.api = None                          # set by _wire()
        self._wire()
        self.view.loadFinished.connect(self._on_page_loaded)

        # Chromium's profile initialisation happens on the FIRST settings()
        # access and measured 1.26 s - by far the largest single cost in
        # startup. It is unavoidable (the page needs a profile), but it does not
        # have to happen before the island is built, so it is done LAST: the
        # island's own construction then overlaps nothing that could have been
        # done first, and the window is ready to show the moment this returns.
        try:
            settings = self.view.settings()
            settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
            settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
            settings.setAttribute(QWebEngineSettings.ScrollAnimatorEnabled, False)
        except Exception:
            pass

        # Keep the compact companion available while opening the dashboard as
        # the primary workspace. The island remains an independent always-on-top
        # surface and can still summon or hide the dashboard on demand.
        from .island import IslandShell
        self._floating = IslandShell(api=self.api,
                                     on_summon=self._bring,
                                     on_quit=self._close_safe,
                                     on_visibility=self._island_vis)
        from launcher.radial import LauncherController
        self._launcher_controller = LauncherController(
            self,
            navigate=lambda page: self._eval(f"activate({json.dumps(page)}, true)"),
            log=lambda text: self._push("log", {"text": f"[Launcher] {text}"}),
        )
        self._floating.gesture_controller = self._launcher_controller
        self.api.floating_state = {"on": False}
        try:
            from jarvis.ui import settings as settings_backend
            self._apply_desktop_preferences(
                settings_backend.get_desktop_preferences())
        except Exception:
            pass
        self._tray = TrayManager(self)
        self._tray.set_status(self.api.chat.provider_status)

        self.stateSig.connect(self._on_state)
        self.logSig.connect(self._on_log)
        self.audioSig.connect(self._on_audio)
        self.contentSig.connect(self._on_content)
        self.panelSig.connect(self._on_panel)
        self.confirmSig.connect(self._on_confirm)
        self.confirmHideSig.connect(lambda: self._push("confirm.hide", None))
        self.playerSig.connect(self._on_player)
        self.briefSig.connect(self._on_brief)
        self.cameraSig.connect(self._on_camera_frame)
        self.floatingSig.connect(self._on_floating)
        self.phoneSig.connect(lambda up: self._push("phone", {"up": bool(up)}))
        self.devicesSig.connect(lambda: self._push("devices.changed", None))
        self.reconfigSig.connect(lambda: self._push("reconfig", None))
        self.evalSig.connect(self._eval)
        self.bringSig.connect(self._bring)
        self.closeSig.connect(self._close_safe)

    # -- setup ---------------------------------------------------------
    def _dark_titlebar(self) -> None:
        """Windows 10/11 dark title bar via DWM attribute."""
        try:
            import ctypes
            hwnd = int(self.winId()) if self.isVisible() else None
        except Exception:
            hwnd = None
        if not hwnd:
            return
        try:
            import ctypes.wintypes as wtypes
            dwm = ctypes.windll.dwmapi
            value = ctypes.c_int(1)
            dwm.DwmSetWindowAttribute(wtypes.HWND(hwnd), 20, ctypes.byref(value), 4)
            dwm.DwmSetWindowAttribute(wtypes.HWND(hwnd), 19, ctypes.byref(value), 4)
        except Exception:
            pass

    def showEvent(self, event) -> None:                    # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, self._dark_titlebar)

    def _wire(self) -> None:
        from .service import NexusAPI
        channel = QWebChannel(self)
        self.bridge = NexusBridge(None)

        def push(etype: str, data) -> None:           # noqa: ANN001
            self.bridge.push(etype, data)

        self.api = NexusAPI(push)
        self.bridge._api = self.api
        channel.registerObject("nexus", self.bridge)
        self.view.page().setWebChannel(channel)
        self.view.load(QUrl.fromLocalFile(str(INDEX)))
        self._orphan_channel = channel
        self.bridge.evt.connect(self._evt_floating)

    # -- signal handlers (GUI thread) ---------------------------------
    def _on_state(self, state: str) -> None:
        self._push("state", {"state": state})

    def _on_log(self, text: str) -> None:
        self._push("log", {"text": str(text)})

    def _on_audio(self, level: float) -> None:
        self._push("audio", {"level": float(level)})

    def _on_content(self, title: str, text: str) -> None:
        self._push("content", {"title": title, "text": text})

    def _on_panel(self, view: str) -> None:
        self._push("panel", {"view": view})

    def _on_confirm(self, title: str, detail: str) -> None:
        self._push("confirm.show", {"title": title, "detail": detail})

    def _on_player(self, url: str, title: str, sources: object) -> None:
        self._push("player", {"url": url, "title": title,
                              "sources": [list(s) if isinstance(s, tuple) else s
                                          for s in (sources or [])]})

    def _on_brief(self, img_bytes: object) -> None:
        if img_bytes is None:
            self._push("brief.image", None)
            return
        b64 = base64.b64encode(img_bytes).decode("ascii")
        self._push("brief.image", {"src": f"data:image/jpeg;base64,{b64}"})

    def _on_camera_frame(self, img_bytes: object) -> None:
        if img_bytes is None:
            self._push("camera.frame", None)
            return
        b64 = base64.b64encode(img_bytes).decode("ascii")
        self._push("camera.frame", {"src": f"data:image/jpeg;base64,{b64}"})

    def _on_floating(self) -> None:
        if self._floating.visible:
            self._floating.hide()
        else:
            self._floating.show()

    def _island_vis(self, visible: bool) -> None:
        """Keep the page's floatState in sync with the pill's visibility."""
        try:
            self.api.floating_state = {"on": bool(visible)}
        except Exception:
            pass
        try:
            self._push("floating", {"on": bool(visible)})
        except Exception:
            pass

    def _evt_floating(self, envelope: str) -> None:
        """Mirror the page's event stream into the Dynamic Island."""
        try:
            env = json.loads(envelope)
            etype = str(env.get("type") or "")
            data = env.get("data")
            if etype == "exit.request":
                self.request_exit()
            if etype == "desktop.preferences" and isinstance(data, dict):
                self._apply_desktop_preferences(data)
            self._floating.handle_event(etype, data)
            if self._tray is not None:
                data = data if isinstance(data, dict) else {}
                if etype == "provider.status":
                    self._tray.set_status(str(data.get("status") or ""))
                elif etype in ("jarvis.state", "state"):
                    state = str(data.get("state") or "").upper()
                    if state == "ERROR":
                        self._tray.set_status("AI PROVIDER ERROR")
                    else:
                        self._tray.set_status(
                            self.api.chat.provider_status,
                            working=state in ("THINKING", "WORKING"))
                self._tray._refresh_actions()
        except Exception:
            pass

    def _apply_desktop_preferences(self, data: dict) -> None:
        self._close_behavior = (
            str(data.get("close_behavior") or "companion")
            if data.get("close_behavior") in ("companion", "tray")
            else "companion")
        self._floating.set_animations_paused(
            bool(data.get("animations_paused")))
        self._floating.set_reduced_motion(bool(data.get("reduced_motion")))

    def request_exit(self) -> None:
        try:
            from core import tasks
            active = int(tasks.active_count())
        except Exception as exc:
            QMessageBox.warning(
                self, "Cannot verify active tasks",
                f"Neo could not check running tasks, so it will stay open.\n{exc}",
                QMessageBox.StandardButton.Ok)
            return
        chat_busy = bool(self.api and self.api.chat.busy)
        if active or chat_busy:
            detail = (f"{active} task(s) and an AI response are active."
                      if chat_busy else f"{active} task(s) are active.")
            answer = QMessageBox.question(
                self, "Exit Neo?", detail + " Exit and stop them?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        if self.on_exit is None:
            self._push("log", {"text": "Neo is still starting. Try Exit again shortly."})
            return
        try:
            self.on_exit()
        except Exception as exc:
            self._push("log", {"text": f"ERR: graceful exit could not start: {exc}"})

    # -- misc ---------------------------------------------------------
    def _push(self, etype: str, data) -> None:
        if hasattr(self, "bridge"):
            self.bridge.push(etype, data)
        else:
            self._push_events.append((etype, data))

    def _eval(self, script: str) -> None:
        try:
            self.view.page().runJavaScript(script)
        except Exception:
            pass

    def _bring(self, page: str | None = None) -> None:
        try:
            self.showNormal()
            self.raise_()
            self.activateWindow()
            if page in ("explain3d", "settings"):
                self._pending_workspace_page = page
                self._activate_pending_page()
        except Exception:
            pass

    def _on_page_loaded(self, success: bool) -> None:
        self._page_loaded = bool(success)
        if success:
            try:
                from jarvis.ui import settings as settings_backend
                self._push("desktop.preferences",
                           settings_backend.get_desktop_preferences())
                self._push("provider.status", {
                    "status": self.api.chat.provider_status,
                    "provider": "", "model": "", "switched": False,
                })
            except Exception:
                pass
        self._activate_pending_page()

    def _activate_pending_page(self) -> None:
        page = self._pending_workspace_page
        if self._page_loaded and page:
            self._pending_workspace_page = None
            self._eval(f"activate({json.dumps(page)}, true)")

    def _close_safe(self) -> None:
        self._shutdown_requested = True
        self.close()

    def set_muted(self, value: bool) -> None:
        value = bool(value)
        if value != self._muted:
            self._muted = value
            self._push("mute", {"muted": value})

    def start_camera(self) -> None:
        if self._cam and self._cam.running and self._cam.is_alive():
            return
        self._cam = CameraThread(
            on_frame=lambda b64: self._push("camera.frame", {"src": f"data:image/jpeg;base64,{b64}"}),
            on_error=lambda err: self._push("camera.error", {"error": err}),
        )
        self._cam.start()

    def stop_camera(self) -> None:
        if self._cam:
            self._cam.running = False
            self._cam = None

    def notify_phone_connected(self) -> None:
        self.phoneSig.emit(True)

    def notify_phone_disconnected(self) -> None:
        self.phoneSig.emit(False)

    def bring_to_front(self) -> None:
        self.bringSig.emit()

    def request_close(self) -> None:
        self.closeSig.emit()

    def show_panel(self, view: str) -> None:
        self.panelSig.emit(str(view))

    def show_content(self, title: str, text: str) -> None:
        self.contentSig.emit(str(title), str(text))

    # -- lifecycle ----------------------------------------------------
    def closeEvent(self, event) -> None:                     # noqa: N802, ARG002
        if not self._shutdown_requested:
            self._window_settings.setValue("geometry", self.normalGeometry())
            self.hide()
            try:
                if self._close_behavior == "tray":
                    self._floating.hide()
                else:
                    from .island import MINI
                    self._floating.show()
                    self._floating.set_companion_state(MINI)
            except Exception as exc:
                self._push("log", {"text": f"ERR: could not restore companion: {exc}"})
            event.ignore()
            return
        # An explicit quit closes the hotkey owner as well as the workspace;
        # ordinary window-close requests are handled above by returning to mini.
        try:
            self.stop_camera()
        except Exception:
            pass
        try:
            self._launcher_controller.shutdown()
        except Exception:
            pass
        try:
            if self.api and self.api.flights.running:
                self.api.flights.toggle({"enabled": False})
        except Exception:
            pass
        self._ready = False
        # The companion is a separate top-level and owns the global hotkey
        # thread, so explicit shutdown must close it before Qt exits.
        try:
            self._floating.close()
        except Exception:
            pass
        try:
            if self.api:
                self.api.shutdown()
        except Exception:
            pass
        if self._tray is not None:
            self._tray._icon.hide()
        self._window_settings.setValue("geometry", self.normalGeometry())
        event.accept()
        if QApplication.instance():
            QApplication.instance().quit()


# ---------------------------------------------------------------------- facade
class NexusUI:
    """What main.py talks to. Same contract as the old `JarvisUI` wrapper."""

    @property
    def on_exit(self) -> Optional[Callable]:
        return self._on_exit_callback

    @on_exit.setter
    def on_exit(self, callback: Optional[Callable]) -> None:
        self._on_exit_callback = callback
        if hasattr(self, "_win"):
            self._win.on_exit = callback

    def __init__(self, face_path: str = "") -> None:         # noqa: ARG002
        self._on_exit_callback: Optional[Callable] = None
        _install_console_filter()
        try:
            QApplication.setHighDpiScaleFactorRoundingPolicy(
                Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        except Exception:
            pass
        # The Dynamic Island (QQuickView) and WebEngine share one process;
        # Qt requires a shared context to initialize both rendering paths.
        try:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts,
                                     True)
        except Exception:
            pass
        self._app = QApplication.instance() or QApplication(sys.argv)
        self._app.setStyle("Fusion")
        self._app.setQuitOnLastWindowClosed(False)
        self._win = NexusWindow()
        self._win.on_exit = self._on_exit_callback

        # Callback slots assigned by main.py (JarvisLive).
        self.on_text_command: Optional[Callable] = None
        self.on_remote_clicked: Optional[Callable] = None
        self.on_interrupt: Optional[Callable] = None
        self.on_exit = None
        self.on_voice_change: Optional[Callable] = None
        self.on_audio_device_change: Optional[Callable] = None
        self.get_plugins: Optional[Callable] = None
        self.request_say: Optional[Callable[[str], None]] = None
        self.on_brief_image_pushed: Optional[Callable] = None
        self.on_study_action: Optional[Callable] = None

        self._win.bridge.host = self                       # bridge → facade calls

        # The island sends text/mic actions straight into the live pipeline.
        try:
            self._win._floating.on_text_command = self.notify_text_command
            self._win._floating.on_toggle_mic = self._toggle_mic
        except Exception:
            pass

        self.root = _RootShim(self._app, self._win._close_safe)
        self._win._floating.show()
        self._win.show()

    # ---- callbacks routed through signals (thread-safe) --------------
    # write_log/audio/state push directly through NexusWindow signals; no extra
    # routing table is needed here, the window owns its own signal wiring.

    # ---- properties --------------------------------------------------
    @property
    def muted(self) -> bool:
        return self._win._muted

    @muted.setter
    def muted(self, v: bool) -> None:
        self._win.set_muted(v)

    @property
    def current_file(self) -> Optional[str]:
        return self._win._current_file

    @property
    def _win_ready(self) -> bool:
        return self._win._ready

    # ---- JarvisLive calls -------------------------------------------
    def set_state(self, state: str) -> None:
        self._win.stateSig.emit(str(state))

    def write_log(self, text: str) -> None:
        message = str(text)
        self._win.logSig.emit(message)
        if message.lstrip().startswith(("ERR:", "FATAL:")):
            api = getattr(self._win, "api", None)
            if api is not None:
                api.submit("runtime.error", {"message": message}, lambda *_: None)

    def speak_local(self, text: str) -> None:
        self._win._push("voice.local.speak", {"text": str(text or "")[:1800]})

    def set_audio_level(self, level: float) -> None:
        self._win.audioSig.emit(float(level))

    def show_content(self, title: str, text: str) -> None:
        self._win.contentSig.emit(str(title), str(text))

    def show_panel(self, view: str) -> None:
        self._win.show_panel(view)

    def show_confirm(self, title: str, detail: str) -> None:
        self._win.confirmSig.emit(str(title), str(detail))

    def set_confirm_token(self, token: str) -> None:
        self._win._push("confirm.token", {"token": str(token)})

    def hide_confirm(self) -> None:
        self._win.confirmHideSig.emit()

    def show_player(self, url: str, title: str = "", sources=None) -> None:
        labels = sources or [("Stream", url)]
        self._win.playerSig.emit(str(url), str(title or ""), labels)

    def hide_player(self) -> None:
        self._win._push("player.hide", None)

    def show_brief_image(self, img_bytes=None) -> None:
        self._win.briefSig.emit(img_bytes)

    def show_flight_arcs(self, arcs) -> None:
        self._win._push("arcs", arcs if arcs else None)

    def study_push(self, action: str, payload: dict) -> None:
        self._win._push("study", {"action": action, "payload": payload})

    def show_camera_frame(self, img_bytes: bytes) -> None:
        self._win.cameraSig.emit(img_bytes)

    def start_camera_stream(self) -> None:
        self._win.start_camera()

    def stop_camera_stream(self) -> None:
        self._win.stop_camera()

    def open_floating(self) -> None:
        self._win.floatingSig.emit()

    def _toggle_mic(self) -> None:
        self.muted = not self.muted

    @property
    def _floating(self):
        """Coucou-style companion; main.py checks this exists before
        advertising the Floating UI voice command."""
        return self._win._floating

    def bring_to_front(self) -> None:
        self._win.bring_to_front()

    def request_close(self) -> None:
        self._win.request_close()

    def eval_js(self, script: str) -> None:
        self._win.evalSig.emit(script)

    def notify_phone_connected(self) -> None:
        self._win.notify_phone_connected()

    def notify_phone_disconnected(self) -> None:
        self._win.notify_phone_disconnected()

    def wait_for_api_key(self) -> None:
        while not self._win._ready:
            time.sleep(0.1)

    def prompt_reconfig(self) -> None:
        self._win._ready = False
        self._win.reconfigSig.emit()
        self._win._ready = True                      # page shows the modal; keep serving

    # ---- direct bridge passthroughs for pages -----------------------
    def notify_text_command(self, text: str, via: str = "text") -> None:
        """Page composer / remote chip → JarvisLive text path."""
        if self.on_text_command:
            try:
                self.on_text_command(text)
            except Exception as exc:                 # noqa: BLE001
                self.write_log(f"ERR: text command failed: {exc}")

    def notify_remote(self, cmd: str) -> None:
        if self.on_remote_clicked:
            try:
                self.on_remote_clicked(cmd)
            except Exception as exc:                 # noqa: BLE001
                self.write_log(f"ERR: remote failed: {exc}")

    def notify_interrupt(self) -> None:
        if self.on_interrupt:
            try:
                self.on_interrupt()
            except Exception as exc:                 # noqa: BLE001
                self.write_log(f"ERR: interrupt failed: {exc}")

    def notify_speak(self, text: str) -> bool:
        if not text or not self.request_say:
            return False
        try:
            self.request_say(text[:1200])
            return True
        except Exception as exc:
            self.write_log(f"ERR: speech request failed: {exc}")
            return False

    def notify_voice_change(self, voice: str) -> None:
        if self.on_voice_change:
            try:
                self.on_voice_change(voice)
            except Exception as exc:                 # noqa: BLE001
                self.write_log(f"ERR: voice change failed: {exc}")

    def notify_audio_device_change(self, payload: dict | None = None) -> None:
        if self.on_audio_device_change:
            try:
                self.on_audio_device_change(payload or {})
            except Exception as exc:                 # noqa: BLE001
                self.write_log(f"ERR: device change failed: {exc}")

    def plugins_for_ui(self) -> list:
        if self.get_plugins:
            try:
                return self.get_plugins() or []
            except Exception as exc:                 # noqa: BLE001
                self.write_log(f"ERR: plugin list failed: {exc}")
        return []


class _RootShim:
    """main.py calls `ui.root.mainloop()`; this runs the Qt loop instead."""

    def __init__(self, app: QApplication, on_destroy: Callable | None = None) -> None:
        self._app = app
        self._on_destroy = on_destroy

    def mainloop(self) -> int:
        return self._app.exec()

    def after(self, ms: int, fn) -> None:
        QTimer.singleShot(int(ms), fn)

    def destroy(self) -> None:
        if self._on_destroy is not None:
            self._on_destroy()
        else:
            self._app.quit()


def run_standalone() -> None:
    """`python -m jarvis.ui.nexus.window` for UI work without the AI stack."""
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu-sandbox")
    ui = NexusUI()
    ui.root.mainloop()


if __name__ == "__main__":
    run_standalone()
