# -*- coding: utf-8 -*-
"""JARVIS Dynamic Island â€” the main desktop interface.

An Apple-Dynamic-Island-style floating pill centred at the top of the
Windows screen: deeper-black rounded glass, thin cyan glow, a tiny animated
robot face. Compact by default: icon + status + waveform. ``Win+J`` or a
click expands it into the full companion: robot face, greeting, chat input,
microphone and the menu row. The menu opens floating tool panels
(``panels.py``) â€” never a dashboard, never a sidebar.

QML (Qt Quick) draws the visuals and springs; this module owns the
windowing, the global hotkey and the backend wiring. Everything runs on the
SAME bridge event stream as the NEXUS window, so the island only shows real
state â€” no simulated data.
"""
from __future__ import annotations

import time
from collections import deque
from pathlib import Path
from typing import Callable
import os
import threading
import sys

from PySide6.QtCore import (QEasingCurve, QEvent, QObject, QPoint,
                            QPropertyAnimation, Property, QRect, QSettings,
                            Qt, QTimer, QUrl, Signal, Slot)
from PySide6.QtCore import QThread
from PySide6.QtGui import QColor, QIcon
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickView

from jarvis.ui.theme import get_saved_accent

BASE = Path(__file__).resolve().parent
QML = BASE / "island.qml"

# -------------------------------------------------------------- constants
MINI_W, MINI_H = 68, 68
PILL_W, PILL_H = 500, 76
COMPACT_W, COMPACT_H = 500, 620
EXPAND_W, EXPAND_H = COMPACT_W, COMPACT_H
NOTIF_H = 112
TOP_GAP = 12
MINI, PILL, COMPACT, WORKSPACE = range(4)
HOTKEY_ID = 0x4A1C09
WM_HOTKEY = 0x0312
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
VK_J = 0x4A

STATE_ALIASES = {"LISTENED": "LISTENING", "CONNECTED": "ONLINE",
                 "CONFIG": "ONLINE", "STARING": "ONLINE",
                 "COMPLETED": "SUCCESS", "DONE": "SUCCESS"}

class AnimationController:
    """Single source of truth for companion activity and motion policy."""

    _ACTIVITY_STATES = {
        "LISTENING": "LISTENING",
        "THINKING": "THINKING",
        "SPEAKING": "SPEAKING",
        "WORKING": "WORKING",
    }

    def __init__(self, on_state: Callable[[str], None]) -> None:
        self._on_state = on_state
        self.activity = "IDLE"
        self.visible = False
        self.enabled = True
        self.notification = False
        self.transition: str | None = None
        self.paused = False
        self.reduced_motion = False
        self._publish()

    def _publish(self) -> None:
        if not self.enabled:
            state = "DISABLED"
        elif not self.visible:
            state = "HIDDEN"
        elif self.transition:
            state = self.transition
        elif self.notification:
            state = "NOTIFICATION"
        else:
            state = self._ACTIVITY_STATES.get(self.activity, "IDLE")
        self._on_state(state)

    def set_activity(self, state: str) -> None:
        normalized = map_state(state)
        self.activity = normalized if normalized in self._ACTIVITY_STATES else "IDLE"
        self._publish()

    def set_visible(self, visible: bool) -> None:
        self.visible = bool(visible)
        self._publish()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self._publish()

    def set_notification(self, active: bool) -> None:
        self.notification = bool(active)
        self._publish()

    def begin_transition(self, expanding: bool) -> None:
        self.transition = "EXPANDING" if expanding else "COLLAPSING"
        self._publish()

    def finish_transition(self) -> None:
        self.transition = None
        self._publish()

    def set_paused(self, paused: bool) -> None:
        self.paused = bool(paused)

    def set_reduced_motion(self, enabled: bool) -> None:
        self.reduced_motion = bool(enabled)


def _install_console_filter() -> None:
    """Replace any inherited sys.stderr with a crash-safe one.

    Under pythonw.exe (which is how JARVIS actually starts) sys.stderr is None,
    and EVERY `print(...)` failure path in this module - including the `except`
    blocks in IslandHotkey.run and IslandShell.show - raises AttributeError on
    None.write instead of reporting. A failed Win+J summon then looked like a
    silent freeze with no traceback anywhere. This also guarantees the stream is
    flushed, so output survives the process being killed.
    """
    try:
        if sys.stderr is not None and getattr(sys.stderr, "write", None):
            return
    except Exception:
        pass
    try:
        from core.paths import USER_DATA_DIR
        log_dir = USER_DATA_DIR / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        sys.stderr = open(log_dir / "island.log", "a", encoding="utf-8",
                          errors="replace")
    except Exception:
        try:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
        except Exception:
            pass


def _panel_alive(panel) -> bool:
    """True when a panel window exists and has not been closed.

    Panels live in a plain dict and are closed by their own QML, which does not
    tell the shell. Touching a closed QQuickView raises RuntimeError (the C++
    object is gone), so every access is gated on this.
    """
    if panel is None:
        return False
    try:
        panel.x()          # a deleted QQuickView raises here
        return True
    except Exception:
        return False


def map_state(word: str) -> str:
    """Raw pipeline state word â†’ one canonical island state word."""
    w = str(word or "").strip().upper()
    if not w:
        return "ONLINE"
    w = STATE_ALIASES.get(w, w)
    for known in ("LISTENING", "THINKING", "SPEAKING", "WORKING",
                  "SUCCESS", "ERROR", "NOTIFICATION"):
        if w.startswith(known):
            return known
    if w.startswith(("OFF", "IDLE", "DISCONNECT", "SLEEP")):
        return "IDLE"
    return "ONLINE"


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


# ----------------------------------------------------------------- hotkey
class IslandHotkey(QThread):
    """Real global ``Win+J`` via ``RegisterHotKey`` + a dedicated message
    pump thread. No polling, no hooks. ``failed`` reports a taken hotkey
    instead of failing silently."""
    fired = Signal()
    failed = Signal(str)

    def run(self) -> None:                                   # noqa: D102
        import ctypes
        import ctypes.wintypes as wt
        user32 = ctypes.windll.user32
        # Native id of THIS thread: QThread.currentThreadId() is static and
        # would return the caller's id, so shutdown() could never wake us.
        self._native_id = int(ctypes.windll.kernel32.GetCurrentThreadId())
        if not user32.RegisterHotKey(None, HOTKEY_ID,
                                     MOD_WIN | MOD_NOREPEAT, VK_J):
            self.failed.emit("Win+J is taken by another program")
            return
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and int(msg.wParam) == HOTKEY_ID:
                self.fired.emit()
        user32.UnregisterHotKey(None, HOTKEY_ID)

    def shutdown(self) -> None:
        import ctypes
        tid = getattr(self, "_native_id", None)
        if not tid:
            return
        try:                      # WM_QUIT ends the loop; run() unregisters
            ctypes.windll.user32.PostThreadMessageW(int(tid), 0x0012, 0, 0)
        except Exception:
            pass


# ----------------------------------------------------------------- bridge
class IslandBridge(QObject):
    """State the QML island reads + the slots the QML island calls."""

    statusTextChanged = Signal()
    audioLevelChanged = Signal()
    mutedChanged = Signal()
    pendingChanged = Signal()
    greetingChanged = Signal()
    accentChanged = Signal()
    notifChanged = Signal()
    expandedChanged = Signal()
    companionStateChanged = Signal()
    chatChanged = Signal()
    modelChanged = Signal()
    alwaysOnTopChanged = Signal()
    stateWordChanged = Signal()
    islandVisibleChanged = Signal()
    animationStateChanged = Signal()
    animationsPausedChanged = Signal()
    reducedMotionChanged = Signal()
    # Eyes follow the cursor (see start_gaze_tracking).
    gazeChanged = Signal()
    # Pinned island: stays open when focus moves elsewhere.
    pinnedChanged = Signal()
    musicChanged = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._status = "NEO ONLINE"
        self._state_word = "ONLINE"
        self._log_line = ""
        self._log_until = 0.0
        self._level = 0.0
        self._levels: deque = deque(maxlen=10)
        self._muted = False
        self._pending = False
        self._greeting = "Hello."
        self._accent = get_saved_accent() or "#00E5FF"
        self._notif_title = ""
        self._notif_detail = ""
        self._notif_active = False
        self._expanded = False
        self._companion_state = MINI
        self._chat_messages: list[dict[str, str]] = []
        self._chat_lock = threading.Lock()
        self._model_text = "MODEL · SELECT IN SETTINGS"
        self._always_on_top = True
        # Cursor-relative gaze, -1..1 on both axes, 0,0 = looking straight ahead.
        self._gaze_x = 0.0
        self._gaze_y = 0.0
        self._gaze_timer: QTimer | None = None
        self._pinned = False
        self._island_visible = False
        self._animation_state = "HIDDEN"
        self._animations_paused = False
        self._reduced_motion = False
        self._music = {"connected": False, "hasTrack": False, "isPlaying": False,
                       "title": "", "artist": "", "album": "", "playlist": "",
                       "artwork": "",
                       "position": 0.0, "duration": 0.0, "volume": 1.0}
        self._music_open = False

        self._tick = QTimer(self)
        self._tick.timeout.connect(self._recompute_status)
        self._tick.start(1000)

    # -- internals ---------------------------------------------------------
    def _set(self, attr: str, value, sig) -> None:
        if getattr(self, attr) == value:
            return
        setattr(self, attr, value)
        sig.emit()

    def _recompute_status(self) -> None:
        if time.time() < self._log_until and self._log_line:
            self._set("_status", self._log_line, self.statusTextChanged)
        else:
            self._set("_status", "NEO ONLINE" if self._state_word == "ONLINE"
                      else "NEO " + self._state_word,
                      self.statusTextChanged)

    def note_log(self, text: str) -> None:
        self._log_line = str(text or "").strip()
        self._log_until = time.time() + 6.0
        self._recompute_status()

    # -- gaze (the face follows the mouse) ---------------------------------
    @Property(float, notify=gazeChanged)                      # noqa: N802
    def gazeX(self) -> float:
        return self._gaze_x

    @Property(float, notify=gazeChanged)                      # noqa: N802
    def gazeY(self) -> float:
        return self._gaze_y

    def start_gaze_tracking(self) -> None:
        """Poll the cursor and publish where the eyes should look.

        A timer instead of a global mouse hook: hooks are global OS state that
        must be torn down, and this only needs ~20 Hz. The polling cost is one
        QCursor.pos() call, and the signal fires only when the value actually
        moves, so a stationary mouse costs nothing.

        The angle is computed against the island's own centre, so the eyes look
        AT the cursor wherever the pill sits on screen - not merely in the same
        direction the mouse moved.
        """
        if self._gaze_timer is not None:
            return
        # Parented to the bridge QObject, so the timer is destroyed with it -
        # a bare QTimer would keep firing into a dead shell and hold the whole
        # island alive after the window closed.
        timer = QTimer(self)
        timer.setInterval(50)
        timer.timeout.connect(self._poll_gaze)
        timer.start()
        self._gaze_timer = timer

    def stop_gaze_tracking(self) -> None:
        if self._gaze_timer is not None:
            try:
                self._gaze_timer.stop()
                self._gaze_timer.deleteLater()
            except Exception:
                pass
            self._gaze_timer = None

    # -- pin ---------------------------------------------------------------
    @Property(bool, notify=pinnedChanged)                    # noqa: N802
    def pinned(self) -> bool:
        """True while the island should stay open when focus moves away.

        Without this the pill collapsed the instant you clicked anywhere else
        (IslandView.event → WindowDeactivate), which is wrong while you are
        reading an answer or typing into it.
        """
        return self._pinned

    @Slot()
    @Slot(bool)
    def togglePin(self, value=None) -> None:                  # noqa: N802
        new = (not self._pinned) if value is None else bool(value)
        if new == self._pinned:
            return
        self._pinned = new
        self.pinnedChanged.emit()
        self.note_log("Pinned open" if new else "Unpinned")

    def _poll_gaze(self) -> None:
        try:
            from PySide6.QtGui import QCursor
            from PySide6.QtWidgets import QApplication
            win = QApplication.instance().activeWindow() if QApplication.instance() else None
            # The shell is a plain Python object, so it is reached via the
            # reference set in IslandShell.__init__, not a Qt parent.
            view = getattr(getattr(self, "_shell_ref", None), "_view", None)
            if view is None or not view.isVisible():
                return
            cur = QCursor.pos()
            geo = view.geometry()
            if geo.width() <= 0 or geo.height() <= 0:
                return
            cx = geo.x() + geo.width() / 2.0
            cy = geo.y() + geo.height() / 2.0
            # Normalise against ~half the screen so distant cursors still read,
            # then clamp: past a certain distance the eyes just look as far as
            # they can turn rather than pointing at nothing.
            span = max(geo.width() * 2.5, 420.0)
            gx = max(-1.0, min(1.0, (cur.x() - cx) / span))
            gy = max(-1.0, min(1.0, (cur.y() - cy) / span))
            self._set_gaze(round(gx, 3), round(gy, 3))
        except Exception:
            # Gaze is decoration; it must never surface as an error.
            pass

    def _set_gaze(self, gx: float, gy: float) -> None:
        if abs(gx - self._gaze_x) < 0.01 and abs(gy - self._gaze_y) < 0.01:
            return
        self._gaze_x = gx
        self._gaze_y = gy
        self.gazeChanged.emit()

    def note_state(self, word: str) -> None:
        self._set("_state_word", map_state(word), self.stateWordChanged)
        self._recompute_status()

    def push_level(self, lv: float) -> None:
        self._levels.append(clamp(float(lv), 0.0, 1.0))
        self._set("_level",
                  round(sum(self._levels) / len(self._levels), 4),
                  self.audioLevelChanged)

    def set_muted(self, v: bool) -> None:
        self._set("_muted", bool(v), self.mutedChanged)

    def set_pending(self, v: bool) -> None:
        self._set("_pending", bool(v), self.pendingChanged)

    def set_greeting(self, v: str) -> None:
        self._set("_greeting", str(v), self.greetingChanged)

    def set_accent(self, v: str) -> None:
        self._set("_accent", str(v) if v else self._accent, self.accentChanged)

    def show_notif(self, title: str, detail: str) -> None:
        self._notif_title = str(title or "")
        self._notif_detail = str(detail or "")
        self._notif_active = bool(title or detail)
        self.notifChanged.emit()

    def clear_notif(self) -> None:
        if not self._notif_active:
            return
        self._notif_active = False
        self.notifChanged.emit()

    def set_expanded(self, v: bool) -> None:
        self.set_companion_state(COMPACT if v else PILL)

    def set_companion_state(self, value: int) -> None:
        state = max(MINI, min(WORKSPACE, int(value)))
        self._set("_companion_state", state, self.companionStateChanged)
        self._set("_expanded", state >= COMPACT, self.expandedChanged)

    def set_always_on_top(self, value: bool) -> None:
        self._set("_always_on_top", bool(value), self.alwaysOnTopChanged)

    def set_model(self, provider: str, model: str) -> None:
        label = f"{str(provider).upper()} · {str(model)}" if model else "MODEL · NOT SET"
        self._set("_model_text", label, self.modelChanged)

    def append_chat(self, role: str, text: str) -> None:
        with self._chat_lock:
            rows = list(self._chat_messages)
            rows.append({"role": str(role), "text": str(text)})
            self._chat_messages = rows[-40:]
        self.chatChanged.emit()

    def update_chat_reply(self, text: str) -> None:
        with self._chat_lock:
            rows = list(self._chat_messages)
            if rows and rows[-1]["role"] == "jarvis":
                rows[-1] = {"role": "jarvis", "text": str(text)}
            else:
                rows.append({"role": "jarvis", "text": str(text)})
            self._chat_messages = rows[-40:]
        self.chatChanged.emit()

    def clear_chat(self) -> None:
        with self._chat_lock:
            self._chat_messages = []
        self.chatChanged.emit()

    def set_island_visible(self, visible: bool) -> None:
        self._set("_island_visible", bool(visible), self.islandVisibleChanged)

    def set_animation_state(self, value: str) -> None:
        self._set("_animation_state", str(value), self.animationStateChanged)

    def set_animations_paused(self, value: bool) -> None:
        self._set("_animations_paused", bool(value), self.animationsPausedChanged)

    def set_reduced_motion(self, value: bool) -> None:
        self._set("_reduced_motion", bool(value), self.reducedMotionChanged)

    def set_music(self, value: dict) -> None:
        value = value if isinstance(value, dict) else {}
        track = value.get("track") if isinstance(value.get("track"), dict) else {}
        connected = bool(value.get("connected"))
        has_track = connected and bool(value.get("hasTrack", bool(track.get("id"))))
        def number(key: str, default: float = 0.0) -> float:
            try:
                result = float(value.get(key, default))
                return result if result == result and abs(result) != float("inf") else default
            except (TypeError, ValueError):
                return default
        state = {
            "connected": connected, "hasTrack": has_track,
            "isPlaying": bool(value.get("isPlaying")) if has_track else False,
            "title": str(track.get("title") or value.get("title") or "")[:180],
            "artist": str(track.get("artist") or value.get("artist") or "")[:180],
            "album": str(track.get("album") or value.get("album") or "")[:180],
            "playlist": str(value.get("playlist") or "")[:180],
            "artwork": str(track.get("artwork") or track.get("artworkUrl") or value.get("artwork") or ""),
            "position": max(0.0, number("position")),
            "duration": max(0.0, number("duration")),
            "volume": max(0.0, min(1.0, number("volume", 1.0))),
        }
        if state != self._music:
            self._music = state
            self.musicChanged.emit()

    @Property(bool, notify=musicChanged)
    def musicAvailable(self):
        return bool(self._music["connected"] and self._music["hasTrack"])

    @Property(bool, notify=musicChanged)
    def musicPlaying(self):
        return bool(self._music["isPlaying"])

    @Property(str, notify=musicChanged)
    def musicTitle(self):
        return self._music["title"]

    @Property(str, notify=musicChanged)
    def musicArtist(self):
        return self._music["artist"]

    @Property(str, notify=musicChanged)
    def musicPlaylist(self):
        return self._music["playlist"]

    @Property(str, notify=musicChanged)
    def musicArtwork(self):
        return self._music["artwork"]

    @Property(float, notify=musicChanged)
    def musicPosition(self):
        return self._music["position"]

    @Property(float, notify=musicChanged)
    def musicDuration(self):
        return self._music["duration"]

    @Property(float, notify=musicChanged)
    def musicVolume(self):
        return self._music["volume"]

    @Property(bool, notify=musicChanged)
    def musicOpen(self):
        return self._music_open

    def set_music_open(self, value: bool) -> None:
        value = bool(value) and self.musicAvailable
        if value != self._music_open:
            self._music_open = value
            self.musicChanged.emit()

    # -- QML-exposed properties --------------------------------------------
    @Property(str, notify=statusTextChanged)
    def statusText(self):                                    # noqa: N802
        return self._status

    @Property(str, notify=stateWordChanged)
    def stateWord(self):                                     # noqa: N802
        return self._state_word

    @Property(float, notify=audioLevelChanged)
    def audioLevel(self):                                    # noqa: N802
        return self._level

    @Property(bool, notify=mutedChanged)
    def muted(self):                                         # noqa: N802
        return self._muted

    @Property(bool, notify=pendingChanged)
    def pending(self):                                       # noqa: N802
        return self._pending

    @Property(str, notify=greetingChanged)
    def greeting(self):                                      # noqa: N802
        return self._greeting

    @Property(str, notify=accentChanged)
    def accent(self):                                        # noqa: N802
        return self._accent

    @Property(str, notify=notifChanged)
    def notifTitle(self):                                    # noqa: N802
        return self._notif_title

    @Property(str, notify=notifChanged)
    def notifDetail(self):                                   # noqa: N802
        return self._notif_detail

    @Property(bool, notify=notifChanged)
    def notifActive(self):                                   # noqa: N802
        return self._notif_active

    @Property(bool, notify=expandedChanged)
    def expanded(self):                                      # noqa: N802
        return self._expanded

    @Property(int, notify=companionStateChanged)
    def companionState(self):                              # noqa: N802
        return self._companion_state

    @Property(list, notify=chatChanged)
    def chatMessages(self):                                # noqa: N802
        with self._chat_lock:
            return list(self._chat_messages)

    @Property(str, notify=modelChanged)
    def modelText(self):                                   # noqa: N802
        return self._model_text

    @Property(bool, notify=alwaysOnTopChanged)
    def alwaysOnTop(self):                                 # noqa: N802
        return self._always_on_top

    @Property(bool, notify=islandVisibleChanged)
    def islandVisible(self):                                 # noqa: N802
        return self._island_visible

    @Property(str, notify=animationStateChanged)
    def animationState(self):                               # noqa: N802
        return self._animation_state

    @Property(bool, notify=animationsPausedChanged)
    def animationsPaused(self):                              # noqa: N802
        return self._animations_paused

    @Property(bool, notify=reducedMotionChanged)
    def reducedMotion(self):                                 # noqa: N802
        return self._reduced_motion

    # -- QML slots -----------------------------------------------------------
    def _shell(self):
        return getattr(self, "_shell_ref", None)

    @Slot()
    def toggleExpanded(self) -> None:                        # noqa: N802
        s = self._shell()
        if s:
            s.toggle_expanded()

    @Slot(bool)
    def hoverCompact(self, entered: bool) -> None:            # noqa: N802
        s = self._shell()
        if s:
            s.hover_compact(bool(entered))

    @Slot()
    def collapse(self) -> None:
        s = self._shell()
        if s:
            s.collapse()

    @Slot()
    def openMusic(self) -> None:
        s = self._shell()
        if s:
            s.open_music()

    @Slot(str)
    def musicControl(self, action: str) -> None:
        s = self._shell()
        if s:
            s.music_control(str(action))

    @Slot(float)
    def musicSetVolume(self, value: float) -> None:
        s = self._shell()
        if s:
            s.music_control("volume", volume=max(0.0, min(1.0, float(value))))

    @Slot(float)
    def musicSeek(self, value: float) -> None:
        s = self._shell()
        if s:
            s.music_control("seek", position=max(0.0, float(value)))

    @Slot()
    def openVynex(self) -> None:
        s = self._shell()
        if s and s.api:
            s.api.submit("music.open", {}, lambda m, r: None)

    @Slot(str)
    def sendText(self, text: str) -> None:                   # noqa: N802
        s = self._shell()
        if s:
            s.send_text(str(text or "").strip())

    @Slot()
    def toggleMic(self) -> None:                             # noqa: N802
        s = self._shell()
        if s:
            s.toggle_mic()

    @Slot(str)
    def sendChat(self, text: str) -> None:                 # noqa: N802
        s = self._shell()
        if s:
            s.send_chat(str(text or "").strip())

    @Slot()
    def clearChat(self) -> None:                           # noqa: N802
        s = self._shell()
        if s:
            s.clear_chat()

    @Slot()
    def cycleCorner(self) -> None:                         # noqa: N802
        s = self._shell()
        if s:
            s.cycle_corner()

    @Slot()
    def toggleAlwaysOnTop(self) -> None:                   # noqa: N802
        s = self._shell()
        if s:
            s.toggle_always_on_top()

    @Slot()
    def cycleModel(self) -> None:                          # noqa: N802
        s = self._shell()
        if s:
            s.cycle_model()

    @Slot(str)
    def menuAction(self, kind: str) -> None:                 # noqa: N802
        s = self._shell()
        if s:
            s.menu_action(str(kind))

    @Slot(float, float)
    def dragPress(self, x: float, y: float) -> None:         # noqa: N802
        s = self._shell()
        if s:
            s.drag_press(x, y)

    @Slot(float, float)
    def dragMove(self, x: float, y: float) -> None:          # noqa: N802
        s = self._shell()
        if s:
            s.drag_move(x, y)

    @Slot(float, float)
    def dragRelease(self, x: float, y: float) -> None:       # noqa: N802
        s = self._shell()
        if s:
            s.drag_release(x, y)


# ------------------------------------------------------------------- view
class IslandView(QQuickView):
    """Frameless, translucent, always-on-top QQuickView that collapses on
    deactivate and handles Esc."""

    def __init__(self, shell: "IslandShell") -> None:
        super().__init__()
        self._shell = shell
        fmt = self.format()
        fmt.setAlphaBufferSize(8)
        self.setFormat(fmt)
        flags = Qt.FramelessWindowHint | Qt.Tool | Qt.NoDropShadowWindowHint
        if shell.always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        self.setFlags(flags)
        self.setColor(QColor(0, 0, 0, 0))
        self.setTitle("Neo")
        # Make the window a REAL top-level window at construction time.
        # QQuickView defers native-window creation until the QML root loads; a
        # window that is still non-native blocks inside the first show().
        if not self.isVisible():
            self.create()

    # animatable alias — QWindow.geometry is not a Q_PROPERTY, so the
    # QPropertyAnimation in IslandShell._morph drives this instead
    @Property(QRect)
    def animGeometry(self) -> QRect:                         # noqa: N802
        return self.geometry()

    @animGeometry.setter
    def animGeometry(self, rect: QRect) -> None:
        self.setGeometry(rect)

    def event(self, e: QEvent) -> bool:                      # noqa: D102
        if e.type() == QEvent.WindowDeactivate:
            try:
                # A pinned island stays put; that is the whole point of pinning.
                if (self.isVisible() and self._shell.bridge.expanded
                        and not self._shell.bridge.pinned
                        and not self._shell.has_active_panel()):
                    self._shell.collapse()
            except Exception:
                pass
        elif e.type() == QEvent.KeyPress and e.key() == Qt.Key_Escape:
            self._shell.collapse()
            return True
        return super().event(e)


# ------------------------------------------------------------------ shell
class IslandShell:
    """Owns the island window and the panels registry. Facade-compatible
    with the old FloatingConsole (toggle/show/hide/visible/handle_event)."""

    def __init__(self, api=None, on_summon=None, on_quit=None,
                 on_visibility=None) -> None:
        self.api = api
        self.on_summon = on_summon
        self.on_quit = on_quit
        self.on_visibility: Callable | None = on_visibility
        self.on_text_command: Callable | None = None
        self.on_toggle_mic: Callable | None = None
        self.gesture_controller = None

        self._view: IslandView | None = None
        self._engine: QQmlEngine | None = None
        self._hotkey: IslandHotkey | None = None
        self._anim: QPropertyAnimation | None = None
        self._morph_notification = False
        self._target_state = PILL
        self._hover_compact = False
        self._hover_collapse_timer = QTimer()
        self._hover_collapse_timer.setSingleShot(True)
        self._hover_collapse_timer.setInterval(320)
        self._hover_collapse_timer.timeout.connect(self._collapse_hover_pill)
        self._music_auto_pill = False
        self._built = False
        self._panels: dict = {}
        self._was_expanded_before_notif = False
        self._was_visible_before_notif = False
        self._state_before_notif = MINI
        self._always_on_top = True
        self._model_options: list[str] = []
        self._selected_model = ""
        self._ollama_url = "http://127.0.0.1:11434"
        self._drag_span: tuple | None = None
        self._drag_origin: tuple | None = None
        # Panel offsets relative to the pill, captured when a drag starts.
        self._panel_rel: dict[str, tuple[int, int]] = {}

        self.bridge = IslandBridge()
        self.bridge._shell_ref = self
        self.animations = AnimationController(self.bridge.set_animation_state)
        self._prefs = QSettings("JarvisNexus", "island")
        saved_position_mode = str(
            self._prefs.value("positionMode", "") or "").strip().lower()
        has_saved_position_mode = saved_position_mode in ("top-centre", "custom")
        self._position_mode = (
            saved_position_mode
            if has_saved_position_mode
            else "top-centre")
        self._screen_name = (
            str(self._prefs.value("screenName", "") or "")
            if has_saved_position_mode else "")
        self._custom_position: tuple[int, int] | None = None
        if self._position_mode == "custom":
            saved_position = self._prefs.value("pos")
            if isinstance(saved_position, str) and "," in saved_position:
                try:
                    x, y = (int(value)
                            for value in saved_position.split(",", 1))
                    self._custom_position = (x, y)
                except ValueError:
                    self._position_mode = "top-centre"
        self._prefs.setValue("positionMode", self._position_mode)
        self._enabled = self._prefs.value("enabled", True, type=bool)
        self._always_on_top = self._prefs.value("alwaysOnTop", True, type=bool)
        self.bridge.set_always_on_top(self._always_on_top)
        self.bridge.set_companion_state(PILL)
        self.animations.set_enabled(self._enabled)
        try:
            from jarvis.ui import settings
            desktop = settings.handle("getDesktop").get("data", {})
            self.set_animations_paused(bool(desktop.get("animations_paused")))
            self.set_reduced_motion(bool(desktop.get("reduced_motion")))
        except Exception:
            pass

        self._notif_timer = QTimer()
        self._notif_timer.setSingleShot(True)
        self._notif_timer.timeout.connect(
            lambda: self._end_notification(restore=True))

        if api is not None:
            try:
                api.submit("settings.getPrefs", {},
                           lambda m, r: self._prefs_ready(r))
            except Exception:
                pass
        else:
            self._prefs_ready({})

        self._shown = False               # source of truth (offscreen-safe)

        # Build the island NOW, while the app is still booting.
        #
        # WHY THIS IS NOT OPTIONAL: creating a QQuickView's native window from
        # inside a running event loop wedges the GUI thread permanently. Measured
        # in this app, identical code, only the timing changed:
        #   show() before app.exec()  -> works, loop stays responsive
        #   show() from a timer       -> show() returns, then the loop never runs
        #                                another callback; Task Manager shows
        #                                "Not responding"
        # Win+J always takes the second case, which is why it froze the app.
        # Building early keeps the native window creation on the boot path, so a
        # summon only flips visibility and is safe at any time.
        try:
            self._build()
        except Exception as exc:                             # noqa: BLE001
            self._report_island_error("build", exc)
            print(f"[island] pre-build failed: {exc}")

        self._hotkey = IslandHotkey()
        # AutoConnection is correct here: IslandHotkey is created on the GUI
        # thread, so `self` (and every widget it owns) belongs to it, and Qt
        # delivers a signal raised on another thread by QUEUEING it to the
        # receiver's thread - which is the GUI thread. Forcing
        # QueuedConnection by hand added nothing; the hotkey already runs.
        self._hotkey.fired.connect(self._on_winj)
        self._hotkey.failed.connect(
            lambda why: self.bridge.note_log(f"{why} — click the pill instead"))
        # QThread.Priority.LowestPriority, not QThread.LowestPriority: both PyQt6
        # and PySide6 keep the enum on the Priority class, so the bare attribute
        # raises AttributeError - which aborted the rest of __init__ and left the
        # island without a view at all.
        self._hotkey.start(QThread.Priority.LowestPriority)

    def _prefs_ready(self, result: dict) -> None:
        """Real Greeting from stored preferences; sensible fallback."""
        try:
            data = result if isinstance(result, dict) else {}
            name = str(data.get("user_name") or "").strip()
            buddy = "Neo"
            if name:
                self.bridge.set_greeting(f"Hello, {name}.")
            else:
                self.bridge.set_greeting(f"{buddy} online.")
        except Exception:
            pass

    # -- build ------------------------------------------------------------
    def _build(self) -> None:
        if self._built:
            return
        view = IslandView(self)
        view.rootContext().setContextProperty("py", self.bridge)
        view.setSource(QUrl.fromLocalFile(str(QML)))
        if view.status() == QQmlComponent.Error:
            errors = "; ".join(e.toString() for e in view.errors()[:4])
            raise RuntimeError(f"island.qml failed to load: {errors}")
        icon = BASE / "assets" / "neo-icon.png"
        if icon.exists():
            view.setIcon(QIcon(str(icon)))
        screen = self._position_screen()
        if screen is not None:
            view.setScreen(screen)
            self._screen_name = screen.name()
            self._prefs.setValue("screenName", self._screen_name)
        view.resize(*self._size_for_state(PILL))
        if self._position_mode == "custom" and self._custom_position is not None:
            try:
                geo = screen.availableGeometry() if screen else QRect()
                x, y = self._clamp_to_geometry(
                    *self._custom_position, view.width(), view.height(), geo)
                view.setPosition(QPoint(x, y))
            except Exception:
                self._position_compact(view)
        else:
            self._position_mode = "top-centre"
            self._prefs.setValue("positionMode", self._position_mode)
            self._position_compact(view)

        self._engine = view.engine() if hasattr(view, "engine") else None
        self._view = view
        self._anim = QPropertyAnimation(view, b"animGeometry", view)
        self._anim.finished.connect(self._finish_morph)
        try:
            view.screenChanged.connect(lambda _screen: self._repair_position())
            from PySide6.QtGui import QGuiApplication
            app = QGuiApplication.instance()
            if app is not None:
                app.screenAdded.connect(self._connect_screen)
                app.screenRemoved.connect(self._repair_position)
                for screen in app.screens():
                    self._connect_screen(screen)
        except Exception:
            pass
        self._built = True

    def _position_compact(self, view: QQuickView) -> None:
        screen = self._position_screen()
        if screen is not None:
            view.setScreen(screen)
            self._screen_name = screen.name()
            self._prefs.setValue("screenName", self._screen_name)
        geo = screen.availableGeometry() if screen else QRect()
        width, height = self._size_for_state(PILL)
        view.resize(width, height)
        x, y = self._top_center_position(geo, width, height)
        view.setPosition(x, y)

    def _position_screen(self):
        try:
            from PySide6.QtGui import QGuiApplication
            screens = QGuiApplication.screens()
            if not screens:
                return None
            for screen in screens:
                if self._screen_name and screen.name() == self._screen_name:
                    return screen
            if self._view is not None:
                current = self._view.screen()
                if current is not None and current in screens:
                    self._screen_name = current.name()
                    return current
            screen = QGuiApplication.primaryScreen() or screens[0]
            self._screen_name = screen.name()
            return screen
        except Exception:
            return None

    def _available_geometry(self) -> QRect:
        screen = self._position_screen()
        return screen.availableGeometry() if screen is not None else QRect()

    @staticmethod
    def _top_center_position(geo: QRect, width: int,
                             height: int) -> tuple[int, int]:
        x = geo.x() + max(0, (geo.width() - width) // 2)
        y = geo.y() + min(TOP_GAP, max(0, geo.height() - height))
        return x, y

    @staticmethod
    def _clamp_to_geometry(x: int, y: int, width: int, height: int,
                           geo: QRect) -> tuple[int, int]:
        if geo.isEmpty():
            return x, y
        width = min(max(1, width), geo.width())
        height = min(max(1, height), geo.height())
        max_x = max(geo.x(), geo.right() - width + 1)
        max_y = max(geo.y(), geo.bottom() - height + 1)
        return min(max(geo.x(), x), max_x), min(max(geo.y(), y), max_y)

    def _geometry_for_state(self, state: int,
                            notif: bool = False) -> QRect:
        geo = self._available_geometry()
        width, height = self._size_for_state(state, notif)
        if (self._position_mode == "custom" and state != COMPACT
                and self._custom_position is not None):
            x, y = self._clamp_to_geometry(
                *self._custom_position, width, height, geo)
        else:
            x, y = self._top_center_position(geo, width, height)
        return QRect(x, y, width, height)

    # -- facade -----------------------------------------------------------
    def show(self) -> None:
        if not self._enabled:
            self.bridge.note_log("Companion is disabled")
            return
        try:
            self._ensure_ready()
            self._view.show()
        except Exception as exc:                             # noqa: BLE001
            self._report_island_error("show", exc)
            print(f"[island] show failed: {exc}")
            return
        self._shown = True
        self.bridge.set_island_visible(True)
        self.animations.set_visible(True)
        self.bridge.start_gaze_tracking()
        self._vis_changed(True)

    def _report_island_error(self, stage: str, exc: Exception) -> None:
        message = f"Floating companion {stage} failed: {exc}"
        try:
            self.bridge.note_log(f"ERR: {message}")
        except Exception:
            pass
        try:
            from core.selfcheck.monitor import record_error
            record_error(message, component="ui.island", severity="critical")
        except Exception:
            pass

    def _ensure_ready(self) -> None:
        """Build the island if the constructor's pre-build did not happen.

        Normally _build() already ran during startup (see __init__). This is the
        fallback for an offscreen/no-QML environment, and it deliberately runs
        on the GUI thread that owns `self`.
        """
        if not self._built:
            self._build()

    def hide(self) -> None:
        self._hover_collapse_timer.stop()
        self._hover_compact = False
        if self._anim is not None and \
                self._anim.state() == QPropertyAnimation.State.Running:
            self._anim.stop()
        if self._view is not None:
            self._view.hide()
        self._shown = False
        self.bridge.set_island_visible(False)
        self.animations.set_visible(False)
        self.bridge.stop_gaze_tracking()
        self._vis_changed(False)

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        self._prefs.setValue("enabled", enabled)
        self.animations.set_enabled(enabled)
        if enabled:
            self.show()
            self._morph_state(PILL)
        else:
            self.hide()
            self.animations.set_enabled(False)

    def set_animations_paused(self, paused: bool) -> None:
        paused = bool(paused)
        self.animations.set_paused(paused)
        self.bridge.set_animations_paused(paused)
        if paused and self._anim is not None and \
                self._anim.state() == QPropertyAnimation.State.Running:
            self._anim.stop()
            self._view.setGeometry(self._anim.endValue())
            self._finish_morph()

    def set_reduced_motion(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self.animations.set_reduced_motion(enabled)
        self.bridge.set_reduced_motion(enabled)

    def _vis_changed(self, visible: bool) -> None:
        if self.on_visibility is not None:
            try:
                self.on_visibility(bool(visible))
            except Exception:
                pass

    def toggle(self) -> None:
        self.hide() if self.visible else self.show()

    @property
    def visible(self) -> bool:
        return bool(self._shown and self._view is not None)

    @property
    def expanded(self) -> bool:
        return self.bridge.expanded

    @property
    def always_on_top(self) -> bool:
        return self._always_on_top

    def close(self) -> None:
        self.hide()
        for kind in list(self._panels.keys()):
            try:
                self._panels.pop(kind).close()
            except Exception:
                pass
        # The island is going away: stop the 20 Hz cursor poll with it.
        try:
            self.bridge.stop_gaze_tracking()
        except Exception:
            pass
        try:
            if self._hotkey is not None:
                self._hotkey.shutdown()
                if not self._hotkey.wait(1500):
                    self._hotkey.terminate()      # never leave a live QThread
                    self._hotkey.wait(500)
        except Exception:
            pass

    # -- evt mirror (JS bridge â†’ island) ----------------------------------
    def handle_event(self, etype: str, data) -> None:
        data = data if isinstance(data, dict) else {}
        if etype == "music.update":
            previous = self.bridge.musicAvailable
            self.bridge.set_music(data)
            available = self.bridge.musicAvailable
            if available and not previous and self.bridge.companionState == MINI:
                self._music_auto_pill = True
                self.set_companion_state(PILL)
            elif not available:
                self.bridge.set_music_open(False)
                if self._music_auto_pill:
                    self._music_auto_pill = False
                    if self.bridge.companionState == PILL:
                        self.set_companion_state(MINI)
        elif etype == "music.artwork":
            merged = dict(self.bridge._music)
            merged["artwork"] = str(data.get("data_url") or "")
            self.bridge.set_music(merged)
        elif etype == "state":
            state = str(data.get("state") or "")
            self.bridge.note_state(state)
            self.animations.set_activity(state)
        elif etype == "jarvis.state":
            state = str(data.get("state") or "")
            self.bridge.note_state(state)
            self.animations.set_activity(state)
        elif etype == "chat.provider":
            provider = str(data.get("provider") or "")
            model = str(data.get("model") or "")
            if provider:
                self.bridge.set_model(provider, model)
                self.bridge.note_log(
                    f"{provider.upper()}" + (f" · {model}" if model else "")
                )
        elif etype == "chat.delta":
            self.bridge.update_chat_reply(str(data.get("text") or ""))
        elif etype == "log":
            t = str(data.get("text") or "").strip()
            if t:
                self.bridge.note_log(t)
        elif etype == "audio":
            self.bridge.push_level(float(data.get("level") or 0.0))
        elif etype == "mute":
            self.bridge.set_muted(bool(data.get("muted")))
        elif etype == "confirm.show":
            self.begin_notification(str(data.get("title") or ""),
                                    str(data.get("detail") or ""))
        elif etype == "confirm.hide":
            self._end_notification(restore=False)
        elif etype == "provider.status":
            label = str(data.get("status") or "").strip()
            if label:
                self.bridge.note_log(label)
        elif etype == "desktop.preferences":
            self.set_animations_paused(bool(data.get("animations_paused")))
            self.set_reduced_motion(bool(data.get("reduced_motion")))
        elif etype == "theme":
            self.bridge.set_accent(str(data.get("accent") or ""))
        elif etype == "flights":
            panel = self._panels.get("flights")
            if panel is not None:
                try:
                    panel.panel_bridge.ingest_flight_evt(data)
                except Exception:
                    pass
        elif etype == "reconfig":
            self.bridge.note_log("Reconfigure API key â€” open the window")
        elif etype == "player":
            self.bridge.note_log("Media player â€” open the Neo window")
        elif etype == "phone":
            self.bridge.note_log("Phone remote " +
                                 ("connected" if data.get("up") else "offline"))

    # -- expand / collapse ---------------------------------------------------
    def expand(self) -> None:
        self.set_companion_state(COMPACT)

    def collapse(self) -> None:
        current = self.bridge.companionState
        if current >= COMPACT:
            if self.bridge.musicOpen:
                self.bridge.set_music_open(False)
            self.set_companion_state(PILL)
        elif current == MINI:
            self.hide()

    def toggle_expanded(self) -> None:
        self._hover_collapse_timer.stop()
        self._hover_compact = False
        if self.bridge.musicOpen:
            self.bridge.set_music_open(False)
            self.set_companion_state(PILL)
            return
        current = (self._target_state if self._anim is not None and
                   self._anim.state() == QPropertyAnimation.State.Running
                   else self.bridge.companionState)
        self.set_companion_state(PILL if current == MINI else
                                 COMPACT if current == PILL else PILL)

    def hover_compact(self, entered: bool) -> None:
        """Let a brief hover reveal the pill; clicks still open the assistant."""
        if entered:
            self._hover_collapse_timer.stop()
            if (self.bridge.companionState == MINI and self.visible
                    and not self.bridge.notifActive and not self.bridge.musicOpen):
                self._hover_compact = True
                self._morph_state(PILL)
        elif self._hover_compact:
            self._hover_collapse_timer.start()

    def _collapse_hover_pill(self) -> None:
        if self._hover_compact and self.bridge.companionState == PILL:
            self._hover_compact = False
            self._morph_state(MINI)

    def open_music(self) -> None:
        if not self.bridge.musicAvailable:
            return
        self.bridge.set_music_open(True)
        self.set_companion_state(COMPACT)
        cover = str(self.bridge._music.get("artwork") or "")
        if self.api and cover and not cover.startswith("data:"):
            self.api.submit("music.artwork", {"coverId": cover},
                lambda m, r: self.handle_event("music.artwork", r) if r.get("ok") else None)

    def music_control(self, action: str, **extra) -> None:
        if not self.bridge.musicAvailable or not self.api:
            return
        if action == "seek":
            duration = self.bridge.musicDuration
            if duration <= 0:
                return
            extra = {"position": min(duration, max(0.0, float(extra.get("position", 0))))}
        if action == "volume" and "volume" in extra:
            extra["volume"] = max(0.0, min(1.0, float(extra["volume"]))) * 100.0
        self.api.submit("music.control", {"action": action, **extra}, lambda m, r: None)

    def set_companion_state(self, state: int) -> None:
        state = max(MINI, min(COMPACT, int(state)))
        if state != PILL:
            self._hover_compact = False
            self._hover_collapse_timer.stop()
        if not self.visible:
            self.show()
        self._morph_state(state)

    def _size_for_state(self, state: int, notif: bool = False) -> tuple[int, int]:
        available = self._available_geometry()
        max_width = max(1, available.width() - 2 * TOP_GAP)
        max_height = max(1, available.height() - 2 * TOP_GAP)
        if state == MINI:
            return min(MINI_W, max_width), min(MINI_H, max_height)
        if state == PILL:
            return min(PILL_W, max_width), min(
                NOTIF_H if notif else PILL_H, max_height)
        return min(COMPACT_W, max_width), min(COMPACT_H, max_height)

    def _morph_state(self, state: int, notif: bool = False) -> None:
        if self._view is None:
            return
        if self._anim is not None and \
                self._anim.state() == QPropertyAnimation.State.Running:
            self._anim.stop()

        cur = self._view.geometry()
        target = self._geometry_for_state(state, notif)
        expanding = (target.width() > cur.width()
                     or target.height() > cur.height())
        self.animations.begin_transition(expanding)
        self._target_state = state
        self._morph_notification = bool(notif)
        self._anim.setStartValue(cur)
        self._anim.setEndValue(target)
        if target == cur or self.animations.paused or self.animations.reduced_motion:
            self._view.setGeometry(target)
            self._finish_morph()
            return

        self._anim.setDuration(260)
        self._anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._anim.start()

    def _finish_morph(self) -> None:
        state = self._target_state
        notif = self._morph_notification
        if self._view is not None and self._anim is not None:
            self._view.setGeometry(self._anim.endValue())
        self.bridge.set_companion_state(state)
        self.animations.finish_transition()
        if state == COMPACT and not notif:
            self._refresh_models()
            QTimer.singleShot(60, self._focus_input)
        if self.visible and not notif:
            self.bridge.start_gaze_tracking()
        else:
            self.bridge.stop_gaze_tracking()

    def has_active_panel(self) -> bool:
        try:
            from PySide6.QtGui import QGuiApplication
            active = QGuiApplication.activeWindow()
            return any(_panel_alive(panel._win) and panel._win is active
                       for panel in self._panels.values())
        except Exception:
            return False

    def _refresh_models(self) -> None:
        if self.api is None:
            return

        def done(_method, result) -> None:
            if not isinstance(result, dict) or not result.get("ok"):
                self.bridge.note_log(str((result or {}).get("error") or
                                         "Could not read installed models"))
                return
            self._ollama_url = str(result.get("base_url") or self._ollama_url)
            self._model_options = [
                str(model.get("name") or "") for model in result.get("models", [])
                if isinstance(model, dict) and model.get("name")
            ]
            self._selected_model = str(result.get("selected") or "")
            if self._selected_model:
                self.bridge.set_model("OLLAMA", self._selected_model)

        self.api.submit("settings.getOllama", {}, done)

    def cycle_model(self) -> None:
        if not self._model_options:
            self._refresh_models()
            self.bridge.note_log("Refreshing installed Ollama models…")
            return
        try:
            index = self._model_options.index(self._selected_model)
        except ValueError:
            index = -1
        selected = self._model_options[(index + 1) % len(self._model_options)]

        def done(_method, result) -> None:
            if not isinstance(result, dict) or not result.get("ok"):
                self.bridge.note_log(str((result or {}).get("error") or
                                         "Could not select the model"))
                return
            self._selected_model = selected
            self.bridge.set_model("OLLAMA", selected)
            self.bridge.note_log(f"Selected {selected}")

        if self.api is None:
            self.bridge.note_log("Model settings are not connected")
            return
        self.api.submit("settings.setOllama",
                        {"base_url": self._ollama_url, "model": selected}, done)

    def cycle_corner(self) -> None:
        self.reset_to_top_centre()

    def reset_to_top_centre(self) -> None:
        from PySide6.QtGui import QGuiApplication
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self._screen_name = screen.name()
            self._prefs.setValue("screenName", self._screen_name)
        self._position_mode = "top-centre"
        self._custom_position = None
        self._prefs.setValue("positionMode", self._position_mode)
        self._prefs.remove("pos")
        if self._view is None:
            return
        self._morph_state(self._target_state, self._morph_notification)

    def toggle_always_on_top(self) -> None:
        self._always_on_top = not self._always_on_top
        self._prefs.setValue("alwaysOnTop", self._always_on_top)
        self.bridge.set_always_on_top(self._always_on_top)
        if self._view is None:
            return
        flags = self._view.flags()
        if self._always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint
        was_visible = self.visible
        geometry = self._view.geometry()
        self._view.setFlags(flags)
        self._view.setGeometry(geometry)
        if was_visible:
            self._view.show()

    def send_chat(self, text: str) -> None:
        if not text:
            return
        self.bridge.append_chat("you", text)
        self.bridge.append_chat("jarvis", "")

        def done(_method, result) -> None:
            if not isinstance(result, dict) or not result.get("ok"):
                self.bridge.update_chat_reply(str((result or {}).get("error") or
                                                  "Assistant request failed"))
                return
            self.bridge.update_chat_reply(str(result.get("reply") or ""))
            if result.get("provider"):
                self.bridge.set_model(str(result["provider"]),
                                      str(result.get("model") or ""))

        self._panel_call("chat.send", {"text": text}, done)

    def clear_chat(self) -> None:
        self.bridge.clear_chat()
        self._panel_call("chat.clear", {}, lambda _method, _result: None)

    def _focus_input(self) -> None:
        try:
            if self._view is not None:
                self._view.requestActivate()
        except Exception:
            pass

    # -- notification ------------------------------------------------------
    def begin_notification(self, title: str, detail: str) -> None:
        self._was_visible_before_notif = self.visible
        self._state_before_notif = self.bridge.companionState
        if not self.visible:
            self.show()                     # approvals must appear even hidden
        self.bridge.show_notif(title, detail)
        self.animations.set_notification(True)
        self._was_expanded_before_notif = self.bridge.expanded
        self._morph_state(PILL, notif=True)
        self._notif_timer.start(5600)

    def _end_notification(self, restore: bool = True) -> None:
        self.bridge.clear_notif()
        self.animations.set_notification(False)
        if not restore:
            return
        if not self._was_visible_before_notif:
            self.hide()
        else:
            self._morph_state(self._state_before_notif)

    # -- actions from QML -----------------------------------------------------
    def send_text(self, text: str) -> None:
        """Hand a typed command to the assistant.

        Runs the dispatch on a WORKER thread. `on_text_command` reaches the live
        Gemini session, and a route that touches disk or network (the local
        feature router, the fallback model, a tool call) would otherwise block
        the GUI thread with the island's animation frozen mid-frame. The bridge
        log is thread-safe: it only emits a signal.
        """
        text = str(text or "").strip()
        if not text:
            return
        cb = self.on_text_command
        if not cb:
            self.bridge.note_log("ERR: assistant is not connected yet")
            return
        self.bridge.note_log("Sending…")

        def run() -> None:
            try:
                cb(text)
            except Exception as exc:                         # noqa: BLE001
                self.bridge.note_log(f"ERR: command failed: {exc}")
                return
            self.bridge.note_log("Command dispatched")

        threading.Thread(target=run, daemon=True, name="island-send").start()

    def toggle_mic(self) -> None:
        cb = self.on_toggle_mic
        if not cb:
            self.bridge.note_log("ERR: microphone control is not ready")
            return
        try:
            cb()
        except Exception as exc:                             # noqa: BLE001
            self.bridge.note_log(f"ERR: mic toggle failed: {exc}")

    def menu_action(self, kind: str) -> None:
        kind = str(kind or "").strip().lower()
        dashboard_pages = {
            "window": None, "3d": "explain3d", "settings": "settings",
            "voice": "voice", "computer": "computer", "apps": "tools",
            "files": "files", "memory": "memory", "skills": "tools",
            "activity": "home", "flights-page": "flights",
        }
        if kind in dashboard_pages:
            self.bridge.note_log("Opening the full Neo window")
            self.hide()
            if self.on_summon:
                try:
                    self.on_summon(dashboard_pages[kind])
                except TypeError:
                    self.on_summon()
        elif kind == "quit":
            if self.on_quit:
                self.on_quit()
        elif kind == "clear":
            self.clear_chat()
        elif kind in ("position", "reset-position"):
            self.reset_to_top_centre()
        elif kind == "top":
            self.toggle_always_on_top()
        elif kind:
            self.open_panel(kind)

    def open_panel(self, kind: str) -> None:
        try:
            from .panels import open_panel
            anchor = (self._view.geometry() if self._view
                      else QRect(0, 0, PILL_W, PILL_H))
            panel = open_panel(kind, anchor, self._panels,
                               call=self._panel_call,
                               gesture_controller=self.gesture_controller)
            if panel is not None:
                self._panels[kind] = panel
        except Exception as exc:                             # noqa: BLE001
            self.bridge.note_log(f"ERR: panel: {exc}")

    def _panel_call(self, method: str, payload: dict, done) -> None:
        """Real backend requests for panels â€” runs on the NexusAPI pool."""
        if self.api is None:
            done(method, {"ok": False, "error": "backend not connected"})
        else:
            self.api.submit(method, payload, done)

    # -- dragging (QML MouseArea coords relative to the pill) --------------
    def drag_press(self, x: float, y: float) -> None:
        self._drag_span = (float(x), float(y))
        if self._view is not None:
            self._drag_origin = (self._view.x(), self._view.y())
            self._panel_rel = {k: (p.x() - self._view.x(), p.y() - self._view.y())
                               for k, p in self._panels.items()
                               if _panel_alive(p)}

    def _follow_panels(self) -> None:
        """Move open panels with the pill, keeping their offset.

        A panel used to stay where it was opened, so dragging the island while a
        panel was visible left the panel floating over nothing. Panels the user
        has dragged themselves are still moved, but that is fine: they are
        anchored to the pill by design and can be dragged again afterwards.
        """
        if self._view is None:
            return
        for kind, (dx, dy) in self._panel_rel.items():
            panel = self._panels.get(kind)
            if _panel_alive(panel):
                try:
                    panel.setPosition(self._view.x() + dx, self._view.y() + dy)
                except Exception:
                    pass

    def drag_move(self, x: float, y: float) -> None:
        if self._drag_span is None or self._drag_origin is None or \
                self._view is None:
            return
        nx = int(self._drag_origin[0] + (x - self._drag_span[0]))
        ny = int(self._drag_origin[1] + (y - self._drag_span[1]))
        nx, ny = self._clamp_to_screens(
            nx, ny, self._view.width(), self._view.height())
        self._view.setPosition(nx, ny)
        self._follow_panels()

    @staticmethod
    def _clamp_to_screens(x: int, y: int, width: int = MINI_W,
                          height: int = MINI_H) -> tuple[int, int]:
        """Keep the entire companion inside the nearest available screen."""
        try:
            from PySide6.QtGui import QGuiApplication
            screens = QGuiApplication.screens()
            if not screens:
                return x, y
            for scr in screens:
                av = scr.availableGeometry()
                if av.contains(QRect(x, y, width, height)):
                    return x, y
            def dist2(scr) -> int:
                av = scr.availableGeometry()
                center_x = x + width // 2
                center_y = y + height // 2
                dx = max(av.x() - center_x, 0, center_x - av.right())
                dy = max(av.y() - center_y, 0, center_y - av.bottom())
                return dx ** 2 + dy ** 2

            near = min(screens, key=dist2).availableGeometry()
            max_x = max(near.x(), near.right() - width + 1)
            max_y = max(near.y(), near.bottom() - height + 1)
            return (min(max(near.x(), x), max_x),
                    min(max(near.y(), y), max_y))
        except Exception:
            return x, y

    def _connect_screen(self, screen) -> None:
        try:
            screen.availableGeometryChanged.connect(self._repair_position)
        except Exception:
            pass

    def _repair_position(self, *_args) -> None:
        if self._view is None or self._drag_span is not None:
            return
        geometry = self._view.geometry()
        target = self._geometry_for_state(
            self._target_state, self._morph_notification)
        if target != geometry:
            if self._anim is not None and \
                    self._anim.state() == QPropertyAnimation.State.Running:
                self._anim.stop()
                self._morph_state(self._target_state, self._morph_notification)
                return
            self._view.setGeometry(target)
            self._save_position()

    def drag_release(self, x: float, y: float) -> None:
        if self._drag_span is not None and self._view is not None:
            geometry = self._view.geometry()
            screen = self._screen_for_rect(geometry)
            if screen is not None:
                self._screen_name = screen.name()
            self._position_mode = "custom"
            self._custom_position = (geometry.x(), geometry.y())
            self._prefs.setValue("positionMode", self._position_mode)
            self._save_position()
        self._drag_span = None
        self._drag_origin = None
        self._panel_rel = {}

    @staticmethod
    def _screen_for_rect(geometry: QRect):
        try:
            from PySide6.QtGui import QGuiApplication
            screens = QGuiApplication.screens()
            if not screens:
                return None
            best = None
            best_area = 0
            center = geometry.center()
            for screen in screens:
                available = screen.availableGeometry()
                overlap = geometry.intersected(available)
                area = max(0, overlap.width()) * max(0, overlap.height())
                if area > best_area:
                    best, best_area = screen, area
            if best is not None:
                return best
            return min(
                screens,
                key=lambda screen: (
                    max(screen.availableGeometry().left() - center.x(), 0,
                        center.x() - screen.availableGeometry().right()) ** 2
                    + max(screen.availableGeometry().top() - center.y(), 0,
                          center.y() - screen.availableGeometry().bottom()) ** 2))
        except Exception:
            return None

    def _save_position(self) -> None:
        if self._view is not None:
            geometry = self._view.geometry()
            screen = self._screen_for_rect(geometry)
            if screen is not None:
                self._screen_name = screen.name()
                self._prefs.setValue("screenName", self._screen_name)
            if self._position_mode == "custom":
                self._custom_position = (geometry.x(), geometry.y())
                self._prefs.setValue("pos", f"{geometry.x()},{geometry.y()}")

    # -- global hotkey -------------------------------------------------------
    def _on_winj(self) -> None:
        """Win+J opens the compact assistant and hides it on the next press."""
        try:
            if not self.visible:
                self.show()
                self._morph_state(COMPACT)
            elif (self._target_state == COMPACT
                  or self.bridge.companionState == COMPACT):
                self.hide()
            else:
                self._morph_state(COMPACT)
        except Exception:
            pass

