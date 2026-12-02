from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import math
import sys
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (QEasingCurve, QPoint, QRect, QPropertyAnimation,
                            QRunnable, QSettings, QThread, QThreadPool, Qt,
                            QTimer, QObject, Signal, Slot)
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QPainter, QPen,
                           QCursor, QPixmap)
from PySide6.QtWidgets import (QApplication, QFileDialog, QMessageBox,
                               QProgressDialog, QWidget, QDialog, QLabel,
                               QVBoxLayout, QDialogButtonBox, QInputDialog)

from .file_ops import (available_formats, convert_files, image_tool,
                       media_tool, pdf_tool, MEDIA_EXTENSIONS)
from .gestures import GestureAdapter
from .services import discover_shortcuts, launch_shortcut, set_command_handler


class RadialWheel(QWidget):
    selected = Signal(str)
    contextRequested = Signal(str)
    filesDropped = Signal(list)

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.resize(560, 560)
        self._items: list[tuple[str, str]] = []
        self._children: dict[str, list[tuple[str, str]]] = {}
        self._active_value = ""
        self._secondary_items: list[tuple[str, str]] = []
        self._mode = ""
        self._hover = -1
        self._secondary_hover = -1
        self._message = ""
        self._animation: QPropertyAnimation | None = None

    def show_at_cursor(self, mode: str, items: list[tuple], message: str = "") -> None:
        self._mode, self._message = mode, message
        self._items = [(str(item[0]), str(item[1])) for item in items[:8]]
        self._children = {str(item[1]): [(str(child[0]), str(child[1]))
                           for child in item[2][:8]]
                          for item in items if len(item) > 2}
        self._active_value = ""
        self._secondary_items = []
        self._hover = -1
        self._secondary_hover = -1
        cursor = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor) or QGuiApplication.primaryScreen()
        bounds = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)
        x = max(bounds.left(), min(cursor.x() - self.width() // 2,
                                   bounds.right() - self.width() + 1))
        y = max(bounds.top(), min(cursor.y() - self.height() // 2,
                                   bounds.bottom() - self.height() + 1))
        self.setGeometry(x, y, self.width(), self.height())
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        if self._animation and self._animation.state() == QPropertyAnimation.State.Running:
            self._animation.stop()
        self._animation = QPropertyAnimation(self, b"windowOpacity", self)
        self._animation.setDuration(145)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.start()
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPoint(self.width() // 2, self.height() // 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(5, 15, 25, 230))
        p.drawEllipse(center, 258, 258)
        p.setPen(QPen(QColor(38, 224, 214, 120), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(center, 254, 254)
        p.setPen(QPen(QColor(80, 185, 255, 75), 1))
        p.drawEllipse(center, 112, 112)
        if self._message:
            p.setPen(QColor("#B8CBD8"))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(QRect(center.x() - 120, center.y() - 28, 240, 56),
                       Qt.AlignmentFlag.AlignCenter, self._message)
        count = len(self._items)
        for i, (label, _value) in enumerate(self._items):
            angle = -math.pi / 2 + 2 * math.pi * i / max(1, count)
            x, y = center.x() + math.cos(angle) * 145, center.y() + math.sin(angle) * 145
            rect = QRect(int(x - 47), int(y - 34), 94, 68)
            active = i == self._hover
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(32, 189, 211, 112 if active else 50))
            p.drawRoundedRect(rect, 17, 17)
            p.setPen(QColor("#E8FAFF" if active else "#BDD4E0"))
            p.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
            p.drawText(rect.adjusted(4, 4, -4, -4),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, label)
        for i, (label, _value) in enumerate(self._secondary_items):
            angle = -math.pi / 2 + 2 * math.pi * i / max(1, len(self._secondary_items))
            x, y = center.x() + math.cos(angle) * 226, center.y() + math.sin(angle) * 226
            rect = QRect(int(x - 46), int(y - 29), 92, 58)
            active = i == self._secondary_hover
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(42, 135, 225, 150 if active else 62))
            p.drawRoundedRect(rect, 15, 15)
            p.setPen(QColor("#E8FAFF" if active else "#BDD4E0"))
            p.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
            p.drawText(rect.adjusted(3, 3, -3, -3),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, label)
        p.setPen(QColor("#8CEEF0"))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.drawText(QRect(center.x() - 52, center.y() - 25, 104, 50),
                   Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                   "JARVIS\nESC to close")

    def _sector_at(self, point: QPoint) -> tuple[str, int]:
        dx, dy = point.x() - self.width() // 2, point.y() - self.height() // 2
        radius = math.hypot(dx, dy)
        if 190 <= radius <= 270 and self._secondary_items:
            angle = (math.atan2(dy, dx) + math.pi / 2) % (2 * math.pi)
            index = int((angle / (2 * math.pi) * len(self._secondary_items) + .5)
                        % len(self._secondary_items))
            return ("secondary", index)
        if 75 <= radius < 190 and self._items:
            angle = (math.atan2(dy, dx) + math.pi / 2) % (2 * math.pi)
            index = int((angle / (2 * math.pi) * len(self._items) + .5)
                        % len(self._items))
            return ("primary", index)
        return ("center", -1)

    def activate_at_cursor(self) -> None:
        """Activate a hovered wheel item, used by an explicit pinch gesture."""
        level, index = self._sector_at(self.mapFromGlobal(QCursor.pos()))
        if level == "secondary" and index >= 0:
            value = self._secondary_items[index][1]
            self.close()
            self.selected.emit(value)
        elif level == "primary" and index >= 0:
            value = self._items[index][1]
            if value in self._children:
                self._active_value = value
                self._secondary_items = self._children[value]
                self._secondary_hover = -1
                self.update()
            else:
                self.close()
                self.selected.emit(value)

    def navigate_swipe(self, direction: int) -> None:
        """Move the current ring selection one item on a detected swipe."""
        if self._secondary_items and self._active_value:
            self._secondary_hover = (self._secondary_hover + direction) % len(self._secondary_items)
        elif self._items:
            self._hover = (self._hover + direction) % len(self._items)
            value = self._items[self._hover][1]
            self._active_value = value
            self._secondary_items = self._children.get(value, [])
            self._secondary_hover = 0 if self._secondary_items else -1
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        level, index = self._sector_at(event.position().toPoint())
        self._hover = index if level == "primary" else -1
        self._secondary_hover = index if level == "secondary" else -1
        active = self._items[self._hover][1] if self._hover >= 0 else self._active_value
        if active != self._active_value:
            self._active_value = active
            self._secondary_items = self._children.get(active, [])
            self._secondary_hover = -1
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        QTimer.singleShot(120, self._close_if_inactive)

    def _close_if_inactive(self) -> None:
        if self.isVisible() and not self.isActiveWindow():
            self.close()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            level, index = self._sector_at(event.position().toPoint())
            if level == "primary" and index >= 0:
                self.contextRequested.emit(self._items[index][1])
            elif level == "secondary" and index >= 0:
                self.contextRequested.emit(self._secondary_items[index][1])
            return
        if event.button() != Qt.MouseButton.LeftButton:
            self.close()
            return
        level, index = self._sector_at(event.position().toPoint())
        if level == "secondary" and index >= 0:
            value = self._secondary_items[index][1]
            self.close()
            self.selected.emit(value)
        elif level == "primary" and index >= 0:
            value = self._items[index][1]
            if value in self._children:
                self._active_value = value
                self._secondary_items = self._children[value]
                self._secondary_hover = -1
                self.update()
            else:
                self.close()
                self.selected.emit(value)
        elif level == "center":
            if math.hypot(event.position().x() - self.width() // 2,
                        event.position().y() - self.height() // 2) < 75:
                self.close()

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802
        paths = [u.toLocalFile() for u in event.mimeData().urls()
                 if u.isLocalFile() and Path(u.toLocalFile()).is_file()]
        if paths:
            self.close()
            self.filesDropped.emit(paths)
            event.acceptProposedAction()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._secondary_hover >= 0:
                value = self._secondary_items[self._secondary_hover][1]
                self.close()
                self.selected.emit(value)
            elif self._hover >= 0:
                value = self._items[self._hover][1]
                if value in self._children and self._children[value]:
                    self._active_value = value
                    self._secondary_items = self._children[value]
                    self._secondary_hover = 0
                else:
                    self.close()
                    self.selected.emit(value)
                self.update()
        elif event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self._hover = (self._hover - 1) % max(1, len(self._items))
            value = self._items[self._hover][1]
            self._active_value = value
            self._secondary_items = self._children.get(value, [])
            self.update()
        elif event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self._hover = (self._hover + 1) % max(1, len(self._items))
            value = self._items[self._hover][1]
            self._active_value = value
            self._secondary_items = self._children.get(value, [])
            self.update()
        else:
            super().keyPressEvent(event)


class LauncherHotkeys(QThread):
    activated = Signal(str)
    failed = Signal(str)
    _MOD_NOREPEAT = 0x4000
    _WM_HOTKEY = 0x0312

    def run(self) -> None:  # noqa: D102
        if sys.platform != "win32":
            self.failed.emit("Global JARVIS launcher shortcuts require Windows.")
            return
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())
        registered: list[int] = []
        for ident, vk, name in ((0x4A2001, 0x77, "convert"),
                                (0x4A2002, 0x78, "edit")):
            if user32.RegisterHotKey(None, ident, self._MOD_NOREPEAT, vk):
                registered.append(ident)
            else:
                self.failed.emit(f"Could not register global F{8 if ident == 0x4A2001 else 9} shortcut.")
        callbacks = []
        hook = None
        try:
            lresult = ctypes.c_ssize_t
            hhook_type = ctypes.c_void_p
            module_type = ctypes.c_void_p
            low_level = ctypes.WINFUNCTYPE(lresult, ctypes.c_int,
                                           ctypes.c_size_t, lresult)
            user32.SetWindowsHookExW.argtypes = [ctypes.c_int, low_level,
                                                  module_type, ctypes.c_ulong]
            user32.SetWindowsHookExW.restype = hhook_type
            user32.CallNextHookEx.argtypes = [hhook_type, ctypes.c_int,
                                               ctypes.c_size_t, lresult]
            user32.CallNextHookEx.restype = lresult
            user32.UnhookWindowsHookEx.argtypes = [hhook_type]
            user32.UnhookWindowsHookEx.restype = ctypes.c_int
            kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
            kernel32.GetModuleHandleW.restype = module_type
            def mouse_callback(code, message, data):
                if code >= 0 and message == 0x0204 and (user32.GetAsyncKeyState(0x10) & 0x8000):
                    self.activated.emit("apps")
                    return 1
                return user32.CallNextHookEx(hook, code, message, data)
            callback = low_level(mouse_callback)
            callbacks.append(callback)
            hook = user32.SetWindowsHookExW(14, callback, kernel32.GetModuleHandleW(None), 0)
            if not hook:
                self.failed.emit("Shift + right-click launcher shortcut is unavailable.")
            message = ctypes.wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == self._WM_HOTKEY:
                    ident = int(message.wParam)
                    self.activated.emit("convert" if ident == 0x4A2001 else "edit")
        except Exception as exc:
            self.failed.emit(f"Global launcher shortcuts stopped: {exc}")
        finally:
            for ident in registered:
                user32.UnregisterHotKey(None, ident)
            if hook:
                user32.UnhookWindowsHookEx(hook)
            callbacks.clear()

    def stop(self) -> None:
        thread_id = getattr(self, "_thread_id", None)
        if thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(thread_id, 0x0012, 0, 0)
            except Exception:
                pass


class FileJob(QThread):
    progress = Signal(int, int, str)
    completed = Signal(object, str)

    def __init__(self, paths: list[str], action: str, value: str = "") -> None:
        super().__init__()
        self.paths, self.action, self.value = paths, action, value
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:  # noqa: D102
        try:
            if self.action == "convert":
                result = convert_files(self.paths, self.value,
                                       progress=self.progress.emit,
                                       cancelled=lambda: self._cancelled)
            elif self.action.startswith("pdf:"):
                result = pdf_tool(self.paths, self.action.split(":", 1)[1])
                self.progress.emit(len(self.paths), len(self.paths), "PDF operation")
            elif self.action.startswith("media:"):
                operation = self.action.split(":", 1)[1]
                result = []
                for index, path in enumerate(self.paths, 1):
                    if self._cancelled:
                        break
                    result.append(media_tool(path, operation,
                        start=self.value.split("|", 1)[0] if self.value else "00:00:00",
                        duration=self.value.split("|", 1)[1] if "|" in self.value else "00:00:10",
                        cancelled=lambda: self._cancelled))
                    self.progress.emit(index, len(self.paths), Path(path).name)
            else:
                result = []
                for index, path in enumerate(self.paths, 1):
                    if self._cancelled:
                        break
                    width, height = (map(int, self.value.split("x", 1))
                                     if self.action == "crop" and self.value else (0, 0))
                    result.append(image_tool(path, self.action,
                        width=int(self.value) if self.action == "resize" else width,
                        height=height))
                    self.progress.emit(index, len(self.paths), Path(path).name)
            self.completed.emit(result, "Cancelled." if self._cancelled else "")
        except Exception as exc:
            self.completed.emit([], str(exc))


class CameraIndicator(QWidget):
    """Persistent on-screen cue while gesture mode owns the webcam."""
    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet(
            "QWidget{background:#101820;border:1px solid #f06b6b;border-radius:14px;}"
            "QLabel{color:#ffe5e5;font:600 10pt 'Segoe UI';padding:7px 12px;}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        label = QLabel("●  CAMERA ACTIVE · GESTURE CONTROL")
        label.setStyleSheet("QLabel{color:#ff7777;border:0;}")
        layout.addWidget(label)
        self.adjustSize()

    def show_indicator(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen:
            bounds = screen.availableGeometry()
            self.move(bounds.right() - self.width() - 18, bounds.top() + 14)
        self.show()
        self.raise_()


class _DiscoverySignals(QObject):
    finished = Signal(object)


class _DiscoveryJob(QRunnable):
    def __init__(self, signals: _DiscoverySignals) -> None:
        super().__init__()
        self.signals = signals

    def run(self) -> None:
        try:
            self.signals.finished.emit(discover_shortcuts())
        except Exception:
            self.signals.finished.emit([])


class LauncherController:
    """Owns the non-blocking radial launcher and bounded local file jobs."""
    def __init__(self, parent, navigate: Callable[[str], None] | None = None,
                 log: Callable[[str], None] | None = None) -> None:
        self.parent = parent
        self.navigate = navigate or (lambda _page: None)
        self.log = log or (lambda _text: None)
        self.settings = QSettings("JarvisNexus", "launcher")
        self.wheel = RadialWheel()
        self.wheel.selected.connect(self._selected)
        self.wheel.contextRequested.connect(self._manage_shortcut)
        self.wheel.filesDropped.connect(self._dropped)
        self._mode = ""
        self._paths: list[str] = []
        self._apps: list[dict[str, str]] = []
        self._command_signals = _DiscoverySignals()
        self._command_signals.finished.connect(self._handle_command)
        self._discovery_signals = _DiscoverySignals()
        self._discovery_signals.finished.connect(self._set_apps)
        self.gestures = GestureAdapter()
        self.gestures.gestureDetected.connect(self._on_gesture)
        self.gestures.statusChanged.connect(self._on_gesture_status)
        self.camera_indicator = CameraIndicator()
        self.camera_indicator.hide()
        self._job: FileJob | None = None
        self._progress: QProgressDialog | None = None
        self.hotkeys = LauncherHotkeys()
        self.hotkeys.activated.connect(self.show)
        self.hotkeys.failed.connect(self.log)
        self.hotkeys.start()
        set_command_handler(self._command_signals.finished.emit)
        # Start-menu inspection is kept away from the UI thread.
        QThreadPool.globalInstance().start(_DiscoveryJob(self._discovery_signals))

    @Slot(str)
    def show(self, mode: str) -> None:
        if self._job and self._job.isRunning():
            self.log("A file operation is already running.")
            return
        self._mode = mode
        if mode == "apps":
            modules = [(name, "module:" + name) for name in
                       ("Home", "Chat", "Computer", "Voice", "Agents", "Files")]
            favorites = [(Path(p).stem[:18], "app:" + p)
                         for p in self.settings.value("favorites", [], type=list)
                         if Path(p).is_file()][:8]
            if not favorites:
                favorites = [("Pin an app", "add-app")]
            folders = [(Path(p).name[:18], "folder:" + p)
                       for p in self.settings.value("folder_favorites", [], type=list)
                       if Path(p).is_dir()][:8]
            if not folders:
                folders = [("Add folder", "add-folder")]
            gesture_actions = [("Enable camera mode", "gesture:enable"),
                               ("Disable", "gesture:disable"),
                               ("Status", "gesture:status")]
            items = [
                ("JARVIS", "category:modules", modules),
                ("Applications", "category:apps",
                 [("Installed apps", "installed"), ("Add shortcut", "add-app")]),
                ("Favorites", "category:favorites", favorites),
                ("Folders", "category:folders", folders),
                ("Gestures", "category:gestures", gesture_actions),
            ]
            self.wheel.show_at_cursor(mode, items, "JARVIS shortcuts · Installed apps")
        elif mode == "favorites":
            self._show_installed(favorites_only=True)
        else:
            self._paths = []
            self.wheel.show_at_cursor(mode,
                [("Choose files", "choose-files"), ("Drop files here", "drop-hint")],
                "F8 · Convert files" if mode == "convert" else "F9 · Image tools")

    def _selected(self, action: str) -> None:
        if action == "choose-files":
            paths, _ = QFileDialog.getOpenFileNames(self.parent, "Choose files for JARVIS")
            if paths:
                self._dropped(paths)
            return
        if action == "installed":
            self._show_installed()
            return
        if action == "favorites":
            self._show_installed(favorites_only=True)
            return
        if action == "add-app":
            path, _ = QFileDialog.getOpenFileName(
                self.parent, "Add application shortcut", "",
                "Applications and shortcuts (*.lnk *.url *.exe)")
            if path:
                favorites = list(self.settings.value("favorites", [], type=list))
                favorites.append(path)
                self.settings.setValue("favorites", list(dict.fromkeys(favorites)))
                self.log(f"Added launcher shortcut: {Path(path).stem}")
            return
        if action == "add-folder":
            path = QFileDialog.getExistingDirectory(self.parent, "Add a frequent folder")
            if path:
                folders = list(self.settings.value("folder_favorites", [], type=list))
                folders.append(str(Path(path).resolve()))
                self.settings.setValue("folder_favorites", list(dict.fromkeys(folders)))
                self.log(f"Added frequent folder: {Path(path).name}")
            return
        if action.startswith("gesture:"):
            operation = action.split(":", 1)[1]
            if operation == "enable":
                self._enable_gestures()
            elif operation == "disable":
                self.gestures.stop()
                self.camera_indicator.hide()
                self.log("Gesture camera stopped.")
            else:
                available, detail = self.gestures.availability()
                state = "Camera active." if self.gestures.active else detail
                if not available:
                    QMessageBox.information(self.parent, "JARVIS gestures", state)
                self.log(state)
            return
        if action.startswith("folder:"):
            path = Path(action.split(":", 1)[1])
            try:
                if not path.is_dir():
                    raise ValueError("That folder is no longer available.")
                if sys.platform == "win32":
                    import os
                    os.startfile(str(path))  # type: ignore[attr-defined]
                else:
                    import subprocess
                    subprocess.Popen(["xdg-open", str(path)], close_fds=True)
                self.log(f"Opened folder: {path.name}")
            except Exception as exc:
                self.log(f"Could not open folder: {exc}")
            return
        if action.startswith("module:"):
            self.navigate(action.split(":", 1)[1].lower())
            return
        if action.startswith("app:"):
            path = action.split(":", 1)[1]
            try:
                name = launch_shortcut(path)
                recent = list(self.settings.value("recent", [], type=list))
                self.settings.setValue("recent", [path] + [p for p in recent if p != path][:7])
                self.log(f"Opened {name}.")
            except Exception as exc:
                self.log(f"Could not launch application: {exc}")
            return
        if action.startswith("format:"):
            self._run_job("convert", action.split(":", 1)[1])
        elif action.startswith("tool:"):
            self._run_job(action.split(":", 1)[1])
        elif action.startswith("pdf:"):
            self._run_job(action)
        elif action.startswith("media:"):
            operation = action.split(":", 1)[1]
            value = ""
            if operation == "trim":
                start, ok = QInputDialog.getText(self.parent, "Trim media",
                    "Start time (HH:MM:SS)")
                if not ok or not start.strip():
                    return
                duration, ok = QInputDialog.getText(self.parent, "Trim media",
                    "Duration (HH:MM:SS)")
                if not ok or not duration.strip():
                    return
                value = start.strip() + "|" + duration.strip()
            self._run_job(action, value)
        elif action == "choose-convert":
            formats = available_formats(self._paths)
            if formats:
                self.wheel.show_at_cursor("convert",
                    [(fmt.upper(), "format:" + fmt) for fmt in formats[:8]],
                    "Choose an output format")

    @Slot(str)
    def _manage_shortcut(self, action: str) -> None:
        if not action.startswith(("app:", "folder:")):
            return
        kind, path = action.split(":", 1)
        if kind == "folder":
            key = "folder_favorites"
            label = "Remove from frequent folders"
            entries = list(self.settings.value(key, [], type=list))
            if path not in entries:
                return
            choice = QMessageBox.question(self.parent, "Frequent folder",
                f"{label}: {Path(path).name}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if choice == QMessageBox.StandardButton.Yes:
                self.settings.setValue(key, [item for item in entries if item != path])
            return
        favorites = list(self.settings.value("favorites", [], type=list))
        is_favorite = path in favorites
        label = "Remove from favorites" if is_favorite else "Pin to favorites"
        choice = QMessageBox.question(self.parent, "Application shortcut",
            f"{label}: {Path(path).stem}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if choice != QMessageBox.StandardButton.Yes:
            return
        if is_favorite:
            favorites = [item for item in favorites if item != path]
        else:
            favorites.append(path)
        self.settings.setValue("favorites", favorites)
        self.log(f"Updated shortcut favorite: {Path(path).stem}")

    def _enable_gestures(self) -> None:
        available, detail = self.gestures.availability()
        if not available:
            QMessageBox.information(self.parent, "JARVIS gestures",
                detail + " Install the optional dependency with `pip install -r requirements-gesture.txt`, then restart JARVIS. The camera was not opened.")
            self.log(detail)
            return
        camera = getattr(self.parent, "_cam", None)
        if camera and getattr(camera, "running", False) and camera.is_alive():
            QMessageBox.information(self.parent, "JARVIS gestures",
                "The camera is already in use by another JARVIS feature. Stop that feature before enabling gestures.")
            return
        answer = QMessageBox.question(self.parent, "Enable gesture camera",
            "JARVIS will process a low-resolution live camera feed for hand gestures. Frames stay in memory and are never saved. Enable the camera now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            started, message = self.gestures.start()
            self.log(message)
            if not started:
                QMessageBox.information(self.parent, "JARVIS gestures", message)

    @Slot(str)
    def _on_gesture_status(self, status: str) -> None:
        push = getattr(self.parent, "_push", None)
        if callable(push):
            push("gesture.status", {
                "active": bool(self.gestures.active), "status": str(status),
            })
        if status == "active":
            self.camera_indicator.show_indicator()
            self.log("Gesture camera active. Live frames are processed in memory only.")
        elif status == "stopped":
            self.camera_indicator.hide()
        elif status.startswith(("Camera", "Gesture tracking stopped")):
            self.camera_indicator.hide()
            self.log(status)

    @Slot(str, float, float)
    def _on_gesture(self, gesture: str, x: float, y: float) -> None:
        if gesture == "open_palm":
            if not self.wheel.isVisible():
                self.show("apps")
        elif gesture == "thumbs_up":
            if self.wheel.isVisible():
                self.wheel.activate_at_cursor()
            else:
                self.show("favorites")
        elif gesture == "point" and self.wheel.isVisible():
            local_x = int(max(0.0, min(1.0, x)) * self.wheel.width())
            local_y = int(max(0.0, min(1.0, y)) * self.wheel.height())
            QCursor.setPos(self.wheel.mapToGlobal(QPoint(local_x, local_y)))
        elif gesture == "pinch" and self.wheel.isVisible():
            local_x = int(max(0.0, min(1.0, x)) * self.wheel.width())
            local_y = int(max(0.0, min(1.0, y)) * self.wheel.height())
            QCursor.setPos(self.wheel.mapToGlobal(QPoint(local_x, local_y)))
            self.wheel.activate_at_cursor()
        elif gesture in {"swipe_left", "swipe_right"} and self.wheel.isVisible():
            self.wheel.navigate_swipe(-1 if gesture == "swipe_left" else 1)
        elif gesture == "closed_hand" and self.wheel.isVisible():
            self.wheel.close()

    @Slot(object)
    def _set_apps(self, apps) -> None:
        self._apps = list(apps or [])
        if self._mode == "apps" and self.wheel.isVisible():
            self._show_installed()
        elif self._mode == "favorites" and self.wheel.isVisible():
            self._show_installed(favorites_only=True)

    @Slot(str)
    def _handle_command(self, command: str) -> None:
        if command.startswith("convert:"):
            output_format = command.split(":", 1)[1]
            paths, _ = QFileDialog.getOpenFileNames(self.parent,
                f"Select files to convert to {output_format.upper()}")
            if paths:
                self._paths = [str(Path(p).resolve()) for p in paths]
                self._run_job("convert", output_format)
        elif command == "favorites":
            self.show("favorites")

    def _show_installed(self, favorites_only: bool = False) -> None:
        if not self._apps:
            self.wheel.show_at_cursor("apps", [("Home", "module:home"),
                ("Try again", "installed"), ("Add shortcut", "add-app")],
                "Installed app list is still loading")
            return
        favorites = list(self.settings.value("favorites", [], type=list))
        by_path = {row["path"].casefold(): row for row in self._apps}
        recent = list(self.settings.value("recent", [], type=list))
        def row_for(raw: str):
            found = by_path.get(str(raw).casefold())
            if found:
                return found
            path = Path(raw)
            if path.is_file() and path.suffix.lower() in {".lnk", ".url", ".exe"}:
                return {"name": path.stem, "path": str(path), "kind": "shortcut"}
            return None
        pinned = [row for p in favorites if (row := row_for(p)) is not None]
        recent_rows = [row for p in recent if (row := row_for(p)) is not None]
        chosen = pinned + [row for row in recent_rows if row not in pinned]
        if not favorites_only:
            chosen += [row for row in self._apps if row not in chosen]
        entries = [(row["name"], "app:" + row["path"]) for row in chosen[:8]]
        if not entries:
            entries = [("Add shortcut", "add-app")]
        self.wheel.show_at_cursor("apps", entries, "Installed shortcuts · click to open")

    def _dropped(self, paths: list[str]) -> None:
        if self._mode == "apps":
            shortcuts, folders = [], []
            for raw in paths:
                path = Path(raw).resolve()
                if path.is_dir():
                    folders.append(str(path))
                elif path.is_file() and path.suffix.lower() in {".lnk", ".url", ".exe"}:
                    shortcuts.append(str(path))
            app_favorites = list(self.settings.value("favorites", [], type=list))
            folder_favorites = list(self.settings.value("folder_favorites", [], type=list))
            app_favorites.extend(p for p in shortcuts if p not in app_favorites)
            folder_favorites.extend(p for p in folders if p not in folder_favorites)
            self.settings.setValue("favorites", app_favorites)
            self.settings.setValue("folder_favorites", folder_favorites)
            self.log(f"Added {len(shortcuts)} app shortcut(s) and {len(folders)} folder(s).")
            return
        self._paths = [str(Path(p).resolve()) for p in paths if Path(p).is_file()]
        if not self._paths:
            self.log("No valid files were selected.")
            return
        if self._mode == "convert":
            formats = available_formats(self._paths)
            if not formats:
                QMessageBox.information(self.parent, "JARVIS file conversion",
                    "No supported converter is available for these files. Image conversion uses Pillow; audio and video conversion needs FFmpeg.")
                return
            items = [(fmt.upper(), "format:" + fmt) for fmt in formats[:8]]
            self.wheel.show_at_cursor("convert", items,
                f"Convert {len(self._paths)} file(s) · originals stay safe")
        else:
            if all(Path(p).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
                   for p in self._paths):
                tools = [("Crop…", "tool:crop"), ("Rotate", "tool:rotate"),
                         ("Resize…", "tool:resize"), ("Compress", "tool:compress"),
                         ("Convert", "choose-convert")]
                items = [("Image tools", "category:image", tools)]
                self.wheel.show_at_cursor("edit", items,
                    f"Image tools · {len(self._paths)} selected")
            elif all(Path(p).suffix.lower() == ".pdf" for p in self._paths):
                try:
                    import pypdf  # noqa: F401
                    pdf_available = True
                except ImportError:
                    try:
                        import PyPDF2  # noqa: F401
                        pdf_available = True
                    except ImportError:
                        pdf_available = False
                if pdf_available:
                    tools = [("Merge", "pdf:merge"), ("Split", "pdf:split"),
                             ("Compress", "pdf:compress"), ("Extract text", "pdf:extract-text")]
                    items = [("PDF tools", "category:pdf", tools)]
                    self.wheel.show_at_cursor("edit", items,
                        f"PDF tools · {len(self._paths)} selected")
                else:
                    QMessageBox.information(self.parent, "JARVIS PDF tools",
                        "PDF editing is unavailable because pypdf/PyPDF2 is not installed. No dependency was installed.")
            elif all(Path(p).suffix.lower() in MEDIA_EXTENSIONS for p in self._paths):
                import shutil
                if shutil.which("ffmpeg"):
                    tools = [("Trim…", "media:trim"), ("Compress", "media:compress"),
                             ("Convert", "choose-convert")]
                    items = [("Audio/video", "category:media", tools)]
                    self.wheel.show_at_cursor("edit", items,
                        f"Audio/video tools · {len(self._paths)} selected")
                else:
                    QMessageBox.information(self.parent, "JARVIS media tools",
                        "Audio/video editing requires FFmpeg. It is not installed, so no conversion was attempted.")
            else:
                formats = available_formats(self._paths)
                if formats:
                    items = [("Documents", "category:documents",
                              [(fmt.upper(), "format:" + fmt) for fmt in formats[:8]])]
                    self.wheel.show_at_cursor("edit", items,
                        f"Available document conversions · {len(self._paths)} selected")
                else:
                    QMessageBox.information(self.parent, "JARVIS file tools",
                        "No compatible converter is installed for this selection. Scanned-document OCR is not enabled unless its engine is installed.")

    def _run_job(self, action: str, value: str = "") -> None:
        if action == "resize":
            width, ok = QInputDialog.getInt(self.parent, "Resize image",
                "Output width in pixels", 1280, 1, 12000)
            if not ok:
                return
            value = str(width)
        elif action == "crop":
            if not self._paths:
                return
            from PIL import Image
            with Image.open(self._paths[0]) as preview:
                max_width, max_height = preview.size
            width, ok = QInputDialog.getInt(self.parent, "Crop image",
                f"Centered crop width (source {max_width} × {max_height})",
                max(1, int(max_width * .8)), 1, max_width)
            if not ok:
                return
            height, ok = QInputDialog.getInt(self.parent, "Crop image",
                "Centered crop height", max(1, int(max_height * .8)), 1, max_height)
            if not ok:
                return
            value = f"{width}x{height}"
        self._job = FileJob(self._paths, action, value)
        self._progress = QProgressDialog("Preparing file operation…", "Cancel", 0,
                                         len(self._paths), self.parent)
        self._progress.setWindowTitle("JARVIS file tools")
        self._progress.setMinimumDuration(0)
        self._progress.canceled.connect(self._job.cancel)
        self._job.progress.connect(self._on_progress)
        self._job.completed.connect(self._on_complete)
        self._job.start()

    @Slot(int, int, str)
    def _on_progress(self, current: int, total: int, name: str) -> None:
        if self._progress:
            self._progress.setMaximum(total)
            self._progress.setValue(current)
            self._progress.setLabelText(f"Processing {name}…")

    @Slot(object, str)
    def _on_complete(self, outputs, error: str) -> None:
        if self._progress:
            self._progress.close()
            self._progress = None
        if error:
            self.log(error)
            if error != "Cancelled.":
                QMessageBox.warning(self.parent, "JARVIS file operation", error)
        elif outputs:
            if len(outputs) == 1 and Path(outputs[0]).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
                self._preview_output(outputs[0])
            message = "Created:\n" + "\n".join(str(p) for p in outputs)
            self.log(f"File operation complete: {len(outputs)} output(s).")
            QMessageBox.information(self.parent, "JARVIS file operation", message)
        self._job = None

    def _preview_output(self, path: str) -> None:
        dialog = QDialog(self.parent)
        dialog.setWindowTitle("Preview edited image")
        layout = QVBoxLayout(dialog)
        image = QLabel()
        pixmap = QPixmap(path)
        image.setPixmap(pixmap.scaled(720, 480, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))
        layout.addWidget(image)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                   QDialogButtonBox.StandardButton.Discard)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            Path(path).unlink(missing_ok=True)

    def shutdown(self) -> None:
        set_command_handler(None)
        self.gestures.stop()
        self.camera_indicator.hide()
        self.hotkeys.stop()
        self.hotkeys.wait(1500)
        if self._job and self._job.isRunning():
            self._job.cancel()
            self._job.wait(1500)
