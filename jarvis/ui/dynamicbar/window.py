"""Native Windows shell for NEO's compact, expandable Dynamic Bar."""
from __future__ import annotations

import json
import base64
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import (QObject, QPoint, QRect, QSettings, Qt, QTimer, Signal,
                            Slot, QUrl, QPropertyAnimation, QEasingCurve)
from PySide6.QtGui import (QAction, QIcon, QDrag, QDesktopServices, QGuiApplication,
                           QImageReader)
from PySide6.QtCore import QMimeData, QBuffer, QIODevice, QSize
from PySide6.QtWidgets import (QApplication, QMainWindow, QMenu, QMessageBox,
                               QSystemTrayIcon, QToolButton, QWidget)
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineSettings

BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[2]
ICON = ROOT / "config" / "neo.ico"
BAR_WIDTH = 540
BAR_HEIGHT = 96
EXPANDED_HEIGHT = 720


class _CameraWorker(threading.Thread):
    def __init__(self, on_frame: Callable[[bytes], None],
                 on_error: Callable[[str], None]) -> None:
        super().__init__(daemon=True, name="neo-camera-preview")
        self.on_frame, self.on_error = on_frame, on_error
        self.stop_event = threading.Event()

    def stop(self) -> None:
        self.stop_event.set()

    def run(self) -> None:
        camera = None
        try:
            import cv2
            camera = cv2.VideoCapture(0)
            if not camera.isOpened():
                self.on_error("No camera is available.")
                return
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, 320)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 240)
            while not self.stop_event.is_set():
                ok, frame = camera.read()
                if not ok:
                    self.on_error("The camera stopped returning frames.")
                    break
                frame = cv2.resize(frame, (320, 240), interpolation=cv2.INTER_AREA)
                encoded, image = cv2.imencode(".jpg", frame,
                                              [cv2.IMWRITE_JPEG_QUALITY, 65])
                if encoded:
                    self.on_frame(image.tobytes())
                self.stop_event.wait(.12)
        except Exception as exc:
            self.on_error(f"Camera preview stopped: {exc}")
        finally:
            if camera is not None:
                camera.release()


class DropView(QWebEngineView):
    itemsDropped = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        mime = event.mimeData()
        items = []
        for url in mime.urls():
            item = url.toLocalFile() if url.isLocalFile() else url.toString()
            if item:
                items.append(item)
        if not items and mime.hasText():
            items = [line.strip() for line in mime.text().splitlines() if line.strip()]
        if items:
            self.itemsDropped.emit(items)
            event.acceptProposedAction()
        else:
            event.ignore()


class Bridge(QObject):
    response = Signal(str)
    event = Signal(str)

    def __init__(self, api, host) -> None:
        super().__init__()
        self.api, self.host = api, host

    @Slot(str, result=str)
    def call(self, message: str) -> str:
        try:
            env = json.loads(message or "{}")
        except (TypeError, ValueError):
            env = {}
        req = str(env.get("req") or "")[:80]
        method = str(env.get("method") or "")[:100]
        data = env.get("data") if isinstance(env.get("data"), dict) else {}
        if method.startswith("ui."):
            result = self._ui(method, data)
            self._deliver(req, method, result)
        elif method:
            self.api.submit(method, data,
                            lambda m, result, request=req: self._deliver(request, m, result))
        else:
            self._deliver(req, "invalid", {"ok": False, "error": "Choose an action first."})
        return req

    def _ui(self, method: str, data: dict) -> dict:
        h = self.host
        try:
            if method == "ui.text":
                h.notify_text_command(str(data.get("text") or ""), "text")
            elif method == "ui.interrupt":
                h.notify_interrupt()
            elif method == "ui.mute":
                h.muted = not h.muted
                return {"ok": True, "muted": h.muted}
            elif method == "ui.tray":
                h.hide_to_tray()
            elif method == "ui.camera.stop":
                h._win.stop_camera()
            elif method == "ui.restore":
                h.open_companion()
            elif method == "ui.dashboard":
                h.open_dashboard()
            elif method == "ui.companion":
                h.open_companion()
            elif method == "ui.exit":
                h._win.request_exit()
            elif method == "ui.top":
                self.window.set_always_on_top(bool(data.get("enabled")))
            elif method == "ui.appearance.get":
                return {"ok": True, **h._win.appearance_settings()}
            elif method == "ui.appearance.set":
                return h._win.set_appearance(data)
            elif method == "ui.reset":
                h._win.reset_position()
            elif method == "ui.gesture":
                h._win.set_gestures(bool(data.get("enabled")))
            elif method == "ui.tray.action":
                return h._win.tray_action(int(data.get("index", -1)),
                                          str(data.get("action") or ""))
            elif method == "ui.openUrl":
                url = QUrl(str(data.get("url") or ""))
                if url.scheme() not in {"https", "http"} or not url.host():
                    return {"ok": False, "error": "Only a valid HTTP or HTTPS link can be opened."}
                return {"ok": QDesktopServices.openUrl(url),
                        "error": "Windows could not open that link."}
            elif method == "ui.expand":
                self.window.set_expanded(bool(data.get("expanded")))
            elif method == "ui.move":
                self.window.move_by_drag_delta(int(data.get("dx") or 0),
                                               int(data.get("dy") or 0))
            elif method == "ui.voice":
                h.notify_voice_change(str(data.get("voice") or ""))
            elif method == "ui.audioDevices":
                h.notify_audio_device_change(data)
            elif method == "ui.plugins":
                return {"ok": True, "plugins": h.plugins_for_ui()}
            elif method == "ui.study":
                callback = getattr(h, "on_study_action", None)
                if callback:
                    callback(str(data.get("action") or ""), data)
                else:
                    return {"ok": False, "error": "Study controls are unavailable."}
            else:
                return {"ok": False, "error": f"Unknown bar action: {method}"}
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:400]}

    def _deliver(self, req: str, method: str, data: dict) -> None:
        try:
            self.response.emit(json.dumps({"req": req, "method": method, "data": data},
                                          ensure_ascii=False, default=str))
        except Exception:
            pass

    def push(self, kind: str, data) -> None:
        self.event.emit(json.dumps({"type": kind, "data": data},
                                   ensure_ascii=False, default=str))


class _RestoreOrb(QToolButton):
    def __init__(self, restore: Callable) -> None:
        super().__init__()
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                            Qt.WindowType.WindowStaysOnTopHint)
        self.setFixedSize(54, 54)
        self.setText("N")
        self.setToolTip("Show NEO")
        self.setStyleSheet("QToolButton{border:2px solid #56bfff;border-radius:27px;"
                           "color:#eaf5ff;background:#11182bea;font-size:24px;"
                           "font-weight:700}QToolButton:hover{background:#263b71}")
        self.clicked.connect(restore)

    def place(self) -> None:
        screen = QApplication.primaryScreen()
        if screen:
            area = screen.availableGeometry()
            self.move(area.right() - self.width() - 24,
                      area.bottom() - self.height() - 28)


class DynamicBarWindow(QMainWindow):
    queuedEvent = Signal(str)
    stateSignal = Signal(str)
    logSignal = Signal(str)
    audioSignal = Signal(float)
    jsSignal = Signal(str)
    restoreSignal = Signal()
    closeSignal = Signal()

    def __init__(self, page: str = "companion.html", floating: bool = True,
                 api=None, host=None) -> None:
        super().__init__()
        self.page_name = page
        self.floating = floating
        self.host = host
        self._ready = True
        self._muted = False
        self._current_file: Optional[str] = None
        self.on_exit: Optional[Callable] = None
        self._loaded = False
        self._pending: list[tuple[str, object]] = []
        self._drag_offset: QPoint | None = None
        self._resize_animation: QPropertyAnimation | None = None
        self._settings = QSettings("NeoByJsparks", "DynamicBar")
        self.setWindowTitle("NEO (Beta) — " + ("Companion" if floating else "Dashboard"))
        flags = Qt.WindowType.FramelessWindowHint
        if floating:
            flags |= Qt.WindowType.Tool
        self._always_on_top = self._settings.value("alwaysOnTop", True, type=bool)
        self._notifications_enabled = self._settings.value("notifications", True, type=bool)
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(500 if floating else 800, 88 if floating else 560)
        if floating:
            self.resize(540, 96)
            self._restore_geometry()
        else:
            screen = QApplication.primaryScreen()
            area = screen.availableGeometry() if screen else QRect(0, 0, 1600, 900)
            self.resize(min(1440, area.width() - 32), min(900, area.height() - 48))
            self._center_on_screen()
        icon = ICON
        if icon.is_file():
            self.setWindowIcon(QIcon(str(icon)))
        self.view = DropView(self)
        self.view.itemsDropped.connect(self._add_tray_items)
        self.view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.view.page().setBackgroundColor(Qt.GlobalColor.transparent)
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        self.setCentralWidget(self.view)
        self._wire_api(api, host)
        self.view.loadFinished.connect(self._page_loaded)
        self.view.load(QUrl.fromLocalFile(str(BASE / page)))
        self.restoreOrb = _RestoreOrb(self.restore)
        self._tray = QSystemTrayIcon(self)
        if icon.is_file():
            self._tray.setIcon(QIcon(str(icon)))
        self._tray.setToolTip("NEO (Beta)")
        menu = QMenu(self)
        menu.addAction(QAction("Show NEO", self, triggered=self.restore))
        menu.addAction(QAction("Hide to tray", self, triggered=self.hide_to_tray))
        menu.addSeparator()
        menu.addAction(QAction("Exit NEO", self, triggered=self.request_exit))
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(lambda reason: self.restore()
                                     if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                                                   QSystemTrayIcon.ActivationReason.DoubleClick)
                                     else None)
        if floating and QSystemTrayIcon.isSystemTrayAvailable():
            self._tray.show()
        self._gesture_adapter = None
        self._camera_stream = None
        self._tray_items: list[str] = []
        self.queuedEvent.connect(self._deliver_event)
        self.stateSignal.connect(lambda value: self._push("state", {"state": value}))
        self.logSignal.connect(lambda value: self._push("log", {"text": value}))
        self.audioSignal.connect(lambda value: self._push("audio", {"level": value}))
        self.jsSignal.connect(self._run_js)
        self.restoreSignal.connect(self.restore)
        self.closeSignal.connect(self._close_now)
        self._session_notifications = False

    def _wire_api(self, api=None, host=None) -> None:
        self.channel = QWebChannel(self)
        self.bridge = Bridge(api, host or self)
        self.bridge.window = self
        self.api = api
        self.channel.registerObject("neo", self.bridge)
        self.view.page().setWebChannel(self.channel)
        if self.api is not None:
            self.api.floating_state = {"on": True}

    def _page_loaded(self, ok: bool) -> None:
        self._loaded = bool(ok)
        if ok:
            try:
                from jarvis.ui import settings
                self._push("desktop.preferences", settings.get_desktop_preferences())
            except Exception:
                pass
            self._push("appearance", self.appearance_settings())
            for kind, data in self._pending:
                self.bridge.push(kind, data)
            self._pending.clear()

    def _push(self, kind: str, data) -> None:
        if not hasattr(self, "bridge"):
            return
        if not self._loaded:
            self._pending.append((str(kind), data))
            return
        self.queuedEvent.emit(json.dumps({"type": str(kind), "data": data},
                                         ensure_ascii=False, default=str))

    def _deliver_event(self, envelope: str) -> None:
        try:
            event = json.loads(envelope)
            if event.get("type") == "notification" and self._notifications_enabled:
                data = event.get("data") if isinstance(event.get("data"), dict) else {}
                self._tray.showMessage(str(data.get("title") or "NEO"),
                                       str(data.get("message") or ""),
                                       QSystemTrayIcon.MessageIcon.Information, 3500)
            self.bridge.push(event["type"], event.get("data"))
        except Exception:
            pass

    def _run_js(self, script: str) -> None:
        try:
            self.view.page().runJavaScript(script)
        except Exception:
            pass

    def set_state(self, state: str) -> None:
        self.stateSignal.emit(str(state))

    def write_log(self, text: str) -> None:
        self.logSignal.emit(str(text))

    def set_audio_level(self, value: float) -> None:
        self.audioSignal.emit(float(value))

    def set_muted(self, value: bool) -> None:
        self._muted = bool(value)
        self._push("mute", {"muted": self._muted})

    def show_panel(self, name: str) -> None:
        self.restore()
        key = str(name or "").strip().lower()
        aliases = {"monitor": "system", "diskmap": "system", "disk map": "system",
                   "gesture": "gestures", "hand gestures": "gestures",
                   "explain3d": "3d", "3d explain": "3d",
                   "selfrepair": "repair", "self-repair": "repair",
                   "agent_manager": "agents", "agent manager": "agents",
                   "history": "activity", "notifications": "activity",
                   "file manager": "files", "file_browser": "files",
                   "weather": "flights", "quakes": "flights"}
        self._push("panel", {"view": aliases.get(key, key)})

    def open_panel(self, name: str) -> None:
        self.show_panel(name)

    def show_content(self, title: str, content: str) -> None:
        self._push("content", {"title": str(title), "text": str(content)})

    def bring_to_front(self, page: str | None = None) -> None:
        self.restore()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if page:
            self._push("panel", {"view": page})

    def request_close(self) -> None:
        self.closeSignal.emit()

    def request_exit(self) -> None:
        if self.on_exit:
            self.on_exit()
        else:
            self.write_log("SYS: NEO is still starting. Try Exit again shortly.")

    def hide_to_tray(self) -> None:
        if self.api is not None:
            self.api.floating_state = {"on": False}
        self.hide()
        self.restoreOrb.place()
        self.restoreOrb.show()

    def restore(self) -> None:
        self.restoreOrb.hide()
        if self.api is not None:
            self.api.floating_state = {"on": True}
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def set_always_on_top(self, enabled: bool) -> None:
        self._always_on_top = bool(enabled)
        self._settings.setValue("alwaysOnTop", bool(enabled))
        flags = self.windowFlags()
        flags = (flags | Qt.WindowType.WindowStaysOnTopHint) if enabled else (
            flags & ~Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowFlags(flags)
        self.show()
        self._push("window.top", {"enabled": bool(enabled)})

    def appearance_settings(self) -> dict:
        return {"glass": self._settings.value("glass", True, type=bool),
                "tint": self._settings.value("tint", 35, type=int),
                "reduced_motion": self._settings.value("reducedMotion", False, type=bool),
                "hover_expand": self._settings.value("hoverExpand", False, type=bool),
                "notifications": self._notifications_enabled}

    def set_appearance(self, data: dict) -> dict:
        current = self.appearance_settings()
        tint = data.get("tint", current["tint"])
        if not isinstance(tint, (int, float)) or not 0 <= tint <= 100:
            return {"ok": False, "error": "Glass tint must be between 0 and 100."}
        settings = {"glass": bool(data.get("glass", current["glass"])),
                    "tint": round(tint),
                    "reduced_motion": bool(data.get("reduced_motion", current["reduced_motion"])),
                    "hover_expand": bool(data.get("hover_expand", current["hover_expand"])),
                    "notifications": bool(data.get("notifications", current["notifications"]))}
        self._settings.setValue("glass", settings["glass"])
        self._settings.setValue("tint", settings["tint"])
        self._settings.setValue("reducedMotion", settings["reduced_motion"])
        self._settings.setValue("hoverExpand", settings["hover_expand"])
        self._settings.setValue("notifications", settings["notifications"])
        self._notifications_enabled = settings["notifications"]
        self._push("appearance", settings)
        return {"ok": True, **settings}

    def reset_position(self) -> None:
        screen = QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRect(0, 0, 1280, 800)
        self.resize(540, 96) if self.floating else self.resize(1440, 900)
        self.move(area.center().x() - self.width() // 2, area.top() + 18)
        self._save_geometry()

    def resize_for_expansion(self, expanded: bool) -> None:
        if not self.floating:
            return
        screen = QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRect(0, 0, 1280, 800)
        h = min(EXPANDED_HEIGHT, max(BAR_HEIGHT, area.height() - 48)) if expanded else BAR_HEIGHT
        if self._resize_animation:
            self._resize_animation.stop()
        current = self.geometry()
        target = QRect(current.center().x() - BAR_WIDTH // 2,
                       current.y(), BAR_WIDTH, h)
        self._resize_animation = QPropertyAnimation(self, b"geometry", self)
        self._resize_animation.setDuration(310 if expanded else 240)
        self._resize_animation.setStartValue(current)
        self._resize_animation.setEndValue(target)
        self._resize_animation.setEasingCurve(
            QEasingCurve.Type.OutBack if expanded else QEasingCurve.Type.OutCubic)
        self._resize_animation.start()
        self._save_geometry()

    def move_by_drag(self, x: int, y: int) -> None:
        self.move(int(x), int(y))

    def set_gestures(self, enabled: bool) -> None:
        if enabled:
            if self._gesture_adapter is None:
                from launcher.gestures import GestureAdapter
                self._gesture_adapter = GestureAdapter(self)
                self._gesture_adapter.statusChanged.connect(
                    lambda state: self._push("gesture.status", {"state": state}))
                self._gesture_adapter.gestureDetected.connect(
                    lambda kind, x, y: self._push("gesture.detected", {
                        "gesture": kind, "x": x, "y": y}))
            ok, message = self._gesture_adapter.start()
            self._push("gesture.status", {"state": message if ok else "unavailable",
                                          "message": message})
        elif self._gesture_adapter is not None:
            self._gesture_adapter.stop()
        else:
            self._push("gesture.status", {"state": "off"})

    def _add_tray_items(self, items: list[str]) -> None:
        added = 0
        for item in items:
            if item not in self._tray_items:
                self._tray_items.append(item)
                added += 1
        self._tray_items = self._tray_items[-100:]
        self._push("tray.items", {"items": list(self._tray_items)})
        self._push("notification", {"title": "Drop tray", "message":
                                     f"Added {added} item(s). Originals were not moved."})

    def tray_action(self, index: int, action: str) -> dict:
        if index < 0 or index >= len(self._tray_items):
            return {"ok": False, "error": "That tray item is no longer available."}
        item = self._tray_items[index]
        try:
            if action == "remove":
                self._tray_items.pop(index)
                self._push("tray.items", {"items": list(self._tray_items)})
                return {"ok": True}
            exists = Path(item).exists()
            if action == "preview":
                path = Path(item)
                if not exists or not path.is_file():
                    return {"ok": False, "error": "Preview is only available for an existing file."}
                if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}:
                    if path.stat().st_size > 30 * 1024 * 1024:
                        return {"ok": False, "error": "Image preview is limited to files under 30 MB."}
                    reader = QImageReader(str(path))
                    size = reader.size()
                    if size.isValid():
                        reader.setScaledSize(size.scaled(QSize(360, 240),
                                                         Qt.AspectRatioMode.KeepAspectRatio))
                    image = reader.read()
                    if image.isNull():
                        return {"ok": False, "error": reader.errorString() or "Could not preview this image."}
                    buffer = QBuffer()
                    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                    image.save(buffer, "PNG")
                    return {"ok": True, "kind": "image", "name": path.name,
                            "src": "data:image/png;base64," + base64.b64encode(buffer.data()).decode("ascii")}
                if path.suffix.lower() in {".txt", ".md", ".json", ".csv", ".log"} and path.stat().st_size <= 65536:
                    return {"ok": True, "kind": "text", "name": path.name,
                            "text": path.read_text(encoding="utf-8", errors="replace")[:12000]}
                return {"ok": False, "error": "Preview is not supported for this file type."}
            if action == "open":
                url = QUrl.fromLocalFile(item) if exists else QUrl(item)
                opened = QDesktopServices.openUrl(url)
                return {"ok": opened,
                        "error": "Windows could not open this item." if not opened else ""}
            mime = QMimeData()
            if exists:
                mime.setUrls([QUrl.fromLocalFile(item)])
            else:
                mime.setText(item)
            if action == "copy":
                QGuiApplication.clipboard().setMimeData(mime)
                return {"ok": True}
            if action == "drag":
                drag = QDrag(self)
                drag.setMimeData(mime)
                drag.exec(Qt.DropAction.CopyAction)
                return {"ok": True}
            return {"ok": False, "error": "Unknown tray action."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:300]}

    def set_expanded(self, expanded: bool) -> None:
        self.resize_for_expansion(expanded)

    def move_by_drag_delta(self, dx: int, dy: int) -> None:
        self.move(self.x() + dx, self.y() + dy)

    @property
    def visible(self) -> bool:
        return self.isVisible()

    def _save_geometry(self) -> None:
        self._settings.setValue("position", self.pos())

    def _restore_geometry(self) -> None:
        screen = QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRect(0, 0, 1280, 800)
        pos = self._settings.value("position")
        if isinstance(pos, QPoint) and area.contains(pos):
            self.move(pos)
        else:
            self.move(area.center().x() - self.width() // 2, area.top() + 18)

    def _center_on_screen(self) -> None:
        screen = QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRect(0, 0, 1600, 900)
        self.move(area.center().x() - self.width() // 2,
                  area.center().y() - self.height() // 2)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 72:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            self._save_geometry()
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:
        if self.floating:
            self.hide_to_tray()
        else:
            self.hide()
        event.ignore()

    def start_camera(self) -> None:
        if self._camera_stream and self._camera_stream.is_alive():
            return
        self._camera_stream = _CameraWorker(
            lambda image: self._push("camera.frame", {"src":
                "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")}),
            lambda error: self._push("camera.error", {"error": error}))
        self._camera_stream.start()
        self._push("camera.status", {"active": True})

    def stop_camera(self) -> None:
        if self._camera_stream:
            self._camera_stream.stop()
            self._camera_stream = None
        self._push("camera.status", {"active": False})

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if sys.platform == "win32" and not self._session_notifications:
            try:
                import ctypes
                self._session_notifications = bool(
                    ctypes.windll.wtsapi32.WTSRegisterSessionNotification(
                        int(self.winId()), 0))
            except Exception:
                self._session_notifications = False

    def nativeEvent(self, event_type, message):  # noqa: N802, ANN001
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == 0x02B1:  # WM_WTSSESSION_CHANGE
                    if msg.wParam == 0x7:
                        self._push("session.state", {"locked": True})
                    elif msg.wParam == 0x8:
                        self._push("session.state", {"locked": False})
            except Exception:
                pass
        return super().nativeEvent(event_type, message)

    def _close_now(self) -> None:
        if self.host is not None and hasattr(self.host, "close_all"):
            self.host.close_all()
            return
        self._ready = False
        try:
            if self._session_notifications:
                import ctypes
                ctypes.windll.wtsapi32.WTSUnRegisterSessionNotification(
                    int(self.winId()))
                self._session_notifications = False
            self.stop_camera()
            if self._gesture_adapter:
                self._gesture_adapter.stop()
            if self.api:
                self.api.shutdown()
        except Exception:
            pass
        self._tray.hide()
        self.restoreOrb.close()
        self.closeEvent = lambda _event: None
        self.hide()
        if QApplication.instance():
            QApplication.instance().quit()


class _RootShim:
    def __init__(self, app: QApplication, close: Callable) -> None:
        self.app, self.close_callback = app, close

    def mainloop(self) -> int:
        return self.app.exec()

    def after(self, ms: int, callback) -> None:
        QTimer.singleShot(int(ms), callback)

    def destroy(self) -> None:
        self.close_callback()


class DynamicBarUI:
    """Drop-in UI facade retained for main.py's realtime voice runtime."""

    def __init__(self, face_path: str = "") -> None:
        self._on_exit_callback = None
        self._app = QApplication.instance() or QApplication(sys.argv)
        self._app.setQuitOnLastWindowClosed(False)
        self._windows: list[DynamicBarWindow] = []
        self._queued_events: list[tuple[str, object]] = []
        from jarvis.backend import DesktopAPI
        self.api = DesktopAPI(self._broadcast)
        self._win = DynamicBarWindow("companion.html", True, self.api, self)
        self.dashboard = DynamicBarWindow("dashboard.html", False, self.api, self)
        self._windows.extend((self._win, self.dashboard))
        self.api.push = self._broadcast
        self.api.chat.push = self._broadcast
        self.root = _RootShim(self._app, self.close_all)
        self.on_text_command: Optional[Callable] = None
        self.on_remote_clicked: Optional[Callable] = None
        self.on_interrupt: Optional[Callable] = None
        self.on_voice_change: Optional[Callable] = None
        self.on_audio_device_change: Optional[Callable] = None
        self.get_plugins: Optional[Callable] = None
        self.request_say: Optional[Callable] = None
        self.on_brief_image_pushed: Optional[Callable] = None
        self.on_study_action: Optional[Callable] = None
        self._win.show()
        self.dashboard.show()
        for kind, data in self._queued_events:
            self._broadcast(kind, data)
        self._queued_events.clear()

    def _broadcast(self, kind: str, data) -> None:
        if not self._windows:
            self._queued_events.append((str(kind), data))
            return
        for window in tuple(self._windows):
            window._push(kind, data)

    def open_dashboard(self) -> None:
        self.dashboard.showNormal()
        self.dashboard.raise_()
        self.dashboard.activateWindow()

    def open_companion(self) -> None:
        self._win.restore()

    def hide_to_tray(self) -> None:
        self.dashboard.hide()
        self._win.hide_to_tray()

    def close_all(self) -> None:
        for window in tuple(self._windows):
            window._ready = False
            try:
                window.stop_camera()
                if window._gesture_adapter:
                    window._gesture_adapter.stop()
                window._tray.hide()
                window.restoreOrb.close()
                window.closeEvent = lambda _event: None
                window.hide()
            except Exception:
                pass
        try:
            self.api.shutdown()
        finally:
            if QApplication.instance():
                QApplication.instance().quit()

    @property
    def on_exit(self):
        return self._on_exit_callback

    @on_exit.setter
    def on_exit(self, callback):
        self._on_exit_callback = callback
        if hasattr(self, "_win"):
            self._win.on_exit = callback
            self.dashboard.on_exit = callback

    @property
    def muted(self) -> bool:
        return self._win._muted

    @muted.setter
    def muted(self, value: bool) -> None:
        self._win.set_muted(value)

    @property
    def current_file(self):
        return self._win._current_file

    @property
    def _win_ready(self) -> bool:
        return self._win._ready

    @property
    def _floating(self):
        return self._win

    def set_state(self, state: str) -> None:
        self._broadcast("jarvis.state", {"state": str(state)})

    def write_log(self, text: str) -> None:
        message = str(text)
        self._broadcast("log", {"text": message})
        if message.lstrip().startswith(("ERR:", "FATAL:")):
            self._win.api.submit("runtime.error", {"message": message}, lambda *_: None)

    def set_audio_level(self, value: float) -> None:
        self._broadcast("audio", {"level": float(value)})

    def show_content(self, title: str, content: str) -> None:
        self._win.show_content(title, content)

    def show_panel(self, name: str) -> None:
        self._win.show_panel(name)

    def show_confirm(self, title: str, detail: str) -> None:
        self._win._push("confirm.show", {"title": title, "detail": detail})

    def set_confirm_token(self, token: str) -> None:
        self._win._push("confirm.token", {"token": token})

    def hide_confirm(self) -> None:
        self._win._push("confirm.hide", None)

    def show_player(self, url: str, title: str = "", sources=None) -> None:
        self._win._push("player", {"url": url, "title": title, "sources": sources or []})

    def hide_player(self) -> None:
        self._win._push("player.hide", None)

    def show_brief_image(self, img_bytes=None) -> None:
        if img_bytes is None:
            self._win._push("brief.image", None)
        else:
            src = "data:image/jpeg;base64," + base64.b64encode(img_bytes).decode("ascii")
            self._win._push("brief.image", {"src": src})

    def show_flight_arcs(self, arcs) -> None:
        self._win._push("arcs", arcs or None)

    def study_push(self, action: str, payload: dict) -> None:
        self._win._push("study", {"action": action, "payload": payload})

    def show_camera_frame(self, img_bytes: bytes) -> None:
        src = "data:image/jpeg;base64," + base64.b64encode(img_bytes).decode("ascii")
        self._win._push("camera.frame", {"src": src})

    def start_camera_stream(self) -> None:
        self._win.start_camera()

    def stop_camera_stream(self) -> None:
        self._win.stop_camera()

    def open_floating(self) -> None:
        self._win.restore()

    def _toggle_mic(self) -> None:
        self.muted = not self.muted

    def bring_to_front(self) -> None:
        self._win.bring_to_front()

    def request_close(self) -> None:
        self._win.request_close()

    def eval_js(self, script: str) -> None:
        self._win.jsSignal.emit(str(script))

    def notify_phone_connected(self) -> None:
        self._win._push("phone", {"up": True})

    def notify_phone_disconnected(self) -> None:
        self._win._push("phone", {"up": False})

    def wait_for_api_key(self) -> None:
        while not self._win._ready:
            time.sleep(.1)

    def prompt_reconfig(self) -> None:
        self._win._push("reconfig", None)

    def notify_text_command(self, text: str, via: str = "text") -> None:
        if self.on_text_command:
            try:
                self.on_text_command(text)
            except Exception as exc:
                self.write_log(f"ERR: text command failed: {exc}")

    def notify_remote(self, cmd: str) -> None:
        if self.on_remote_clicked:
            self.on_remote_clicked(cmd)

    def notify_interrupt(self) -> None:
        if self.on_interrupt:
            self.on_interrupt()

    def notify_speak(self, text: str) -> bool:
        if not text or not self.request_say:
            return False
        self.request_say(str(text)[:1200])
        return True

    def notify_voice_change(self, voice: str) -> None:
        if self.on_voice_change:
            self.on_voice_change(voice)

    def notify_audio_device_change(self, payload: dict | None = None) -> None:
        if self.on_audio_device_change:
            self.on_audio_device_change(payload or {})

    def plugins_for_ui(self) -> list:
        if self.get_plugins:
            try:
                return self.get_plugins() or []
            except Exception as exc:
                self.write_log(f"ERR: plugin list failed: {exc}")
        return []
