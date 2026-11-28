# -*- coding: utf-8 -*-
"""Coucou-style floating top panel for JARVIS NEXUS.

**DEPRECATED — superseded by ``island.py`` (the Dynamic Island).**
No longer imported by ``window.py``; kept only as a design-token reference.
Do not re-wire it: the small animated robot face now lives inside the island
pill, and panels live in ``panels.py``.

A frameless, translucent, always-on-top glass pill that mirrors the live
assistant state: state word, audio-reactive waveform, clock, mic-mute dot and
a pending-approval ring. It is a *companion* like the Coucou desktop pet —
it hovers over everything, can be dragged anywhere, and opens the main window
on click.

Deliberately native Qt painting, NOT a second QWebEngineView: the machine has
8 GB of RAM and a second Chromium render process is not worth a duplicate of
the page. The bar mirrors exactly what the page island shows because both
consume the same `evt` channel (state / audio / log / mute / confirm.*).
"""
from __future__ import annotations

import json
import math
import time
from collections import deque
from datetime import datetime

from PySide6.QtCore import QRectF, QSettings, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import QMenu, QWidget

from jarvis.ui.theme import get_saved_accent

STATE_COLORS = {
    "listened":  "#00e5ff",
    "listening": "#00e5ff",
    "speaking":  "#61ffd5",
    "thinking":  "#ffb454",
    "disconnect": "#ff5d73",
    "error":     "#ff5d73",
}
IDLE_COLOR = "#8fb7c3"

BAR_W, BAR_H, BAR_RADIUS = 540, 72, 36
WAVE_W, WAVE_H = 128, 34


class FloatingBar(QWidget):
    """The painted glass pill. All data arrives via ``handle_event``."""

    def __init__(self, on_click=None) -> None:
        super().__init__(None, Qt.FramelessWindowHint
                         | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(BAR_W, BAR_H)
        self.on_click = on_click

        self.accent = get_saved_accent() or "#00e5ff"
        self.state_word = "ONLINE"
        self._level = 0.0
        self._levels: deque[float] = deque(maxlen=26)
        self._last_audio_ts = 0.0
        self._muted = False
        self._pending = 0
        self._log_line = ""
        self._log_until = 0.0
        self._last_visible = time.time()

        settings = QSettings("JarvisNexus", "floating")
        home = self.screen().geometry() if self.screen() else None
        pos = settings.value("pos")
        if isinstance(pos, str) and "," in pos:
            from PySide6.QtCore import QPoint
            x, y = (int(v) for v in pos.split(","))
            self.move(x, y)
        elif home is not None:                      # default: top-centre
            self.move(home.x() + (home.width() - BAR_W) // 2, home.y() + 14)

        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick)
        self._clock.start(50)

    # ---------------------------------------------------------------- data
    def handle_event(self, etype: str, data) -> None:
        """Feed a bridge event. Safe from any thread (Qt marshals via evt)."""
        if etype == "state":
            word = str((data or {}).get("state", "")).strip().upper()
            if word:
                self.state_word = word
            self.repaint()
        elif etype == "audio":
            level = float((data or {}).get("level", 0.0))
            self._level = max(level, self._level * 0.86)
            self._levels.append(level)
            self._last_audio_ts = time.time()
        elif etype == "log":
            text = str((data or {}).get("text", "")).strip()
            if text:
                self._log_line = text[:52]
                self._log_until = time.time() + 6.0
        elif etype == "mute":
            self._muted = bool((data or {}).get("muted"))
        elif etype == "confirm.show":
            self._pending += 1
        elif etype == "confirm.hide":
            self._pending = max(0, self._pending - 1)
        elif etype == "theme":
            accent = str((data or {}).get("accent") or "")
            if len(accent) in (4, 7) and accent.startswith("#"):
                self.accent = accent

    def _tick(self) -> None:
        self.update()

    def refresh_accent(self) -> None:
        self.accent = get_saved_accent() or self.accent

    # ------------------------------------------------------------ painting
    def paintEvent(self, event) -> None:                     # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0.5, 0.5, BAR_W - 1, BAR_H - 1)
        accent = QColor(self.accent)

        def tint(base: QColor, alpha: int) -> QColor:
            """QColor with an alpha override (#rrggbbaa is CSS-only: Qt
            parses an 8-digit hex as #AARRGGBB, which once tinted the whole
            bar gold)."""
            c = QColor(base)
            c.setAlpha(alpha)
            return c

        # ---- glass body -------------------------------------------------
        p.setBrush(QBrush(QColor(6, 14, 21, 216)))
        p.setPen(QPen(tint(accent, 64), 1.2))
        p.drawRoundedRect(rect, BAR_RADIUS, BAR_RADIUS)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(tint(accent, 46)))
        p.drawRoundedRect(QRectF(1.5, 1.5, BAR_W - 3, BAR_H * 0.55),
                          BAR_RADIUS, BAR_RADIUS)

        # ---- state colour ------------------------------------------------
        word = self.state_word.lower()
        color = QColor(STATE_COLORS.get(word, IDLE_COLOR) or IDLE_COLOR)
        if word not in ("listened", "listening", "speaking", "thinking"):
            color = QColor(IDLE_COLOR)
        busy = word in ("listened", "listening", "speaking", "thinking",
                        "disconnect", "error")
        pulse = (math.sin(time.time() * 4.0) + 1.0) / 2.0 if busy else 0.0

        # ---- hex-core dot ------------------------------------------------
        dot_x, dot_y, dot_r = 34, BAR_H / 2, 11
        self._hex(p, dot_x, dot_y, dot_r + pulse * 2.0,
                  tint(accent, 98))
        core = tint(accent, 200 + int(55 * pulse))
        self._hex(p, dot_x, dot_y, dot_r + pulse * 1.5, core)
        p.setBrush(QBrush(QColor(6, 14, 21)))
        p.setPen(Qt.NoPen)
        self._hex(p, dot_x, dot_y, dot_r * 0.45 + pulse, QColor(6, 14, 21))
        center = tint(accent, 120 + int(120 * pulse))
        p.setBrush(QBrush(center))
        self._hex(p, dot_x, dot_y, 3.2 + pulse * 1.4, center, hatch=False)

        # ---- name + state text ------------------------------------------
        name_font = QFont("Consolas", 15)
        name_font.setBold(True)
        name_font.setLetterSpacing(QFont.PercentageSpacing, 108)
        st_font = QFont("Consolas", 9)
        st_font.setLetterSpacing(QFont.PercentageSpacing, 130)

        log_shown = bool(self._log_line) and time.time() < self._log_until
        p.setFont(name_font)
        p.setPen(QColor("#e8ffff"))
        p.drawText(QRectF(58, 16, 130, 20), Qt.AlignVCenter, "JARVIS")
        p.setFont(st_font)
        state_text = self._log_line if log_shown else self.state_word
        p.setPen(color if not log_shown else tint(accent, 204))
        p.drawText(QRectF(58, 36, 150, 14), Qt.AlignVCenter, state_text.upper())

        # ---- waveform ----------------------------------------------------
        self._paint_wave(p, 224, BAR_H / 2, accent)

        # ---- clock -------------------------------------------------------
        clock_font = QFont("Consolas", 14)
        clock_font.setLetterSpacing(QFont.PercentageSpacing, 104)
        p.setFont(clock_font)
        now = datetime.now().strftime("%H:%M")
        fm = QFontMetrics(clock_font)
        cw = fm.horizontalAdvance(now)
        p.setPen(accent)
        p.drawText(QRectF(BAR_W - 150, 0, cw + 8, BAR_H),
                   Qt.AlignVCenter, now)

        # ---- status dots (mic + approvals) -------------------------------
        dot2_x = BAR_W - 60
        if self._muted:
            p.setPen(QPen(QColor("#ff5d73"), 1.4))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QRectF(dot2_x - 5, dot_y - 5, 10, 10))
            p.drawLine(int(dot2_x - 7), int(dot_y - 7),
                       int(dot2_x + 7), int(dot_y + 7))
        else:
            p.setPen(QPen(tint(accent, 102), 1.2))
            p.setBrush(QBrush(tint(accent, 176)))
            p.drawEllipse(QRectF(dot2_x - 4, dot_y - 7, 8, 8))
        p.setPen(tint(accent, 85))
        p.setFont(QFont("Consolas", 7))
        p.drawText(QRectF(dot2_x - 24, dot_y + 6, 48, 10),
                   Qt.AlignCenter, "MIC ACTIVE" if not self._muted
                   else "MUTED")

        if self._pending:
            ring = QColor("#ffb454")
            p.setBrush(QBrush(ring))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QRectF(dot2_x + 8, dot_y - 10, 7, 7))
            p.setPen(QColor("#ffb454"))
            p.setFont(QFont("Consolas", 7))
            p.drawText(QRectF(dot2_x - 10, dot_y + 6, 58, 18),
                       Qt.AlignCenter, f"{self._pending} APPROVAL")

        p.end()

    def _paint_wave(self, p: QPainter, cx: float, cy: float,
                    accent: QColor) -> None:
        idle = time.time() - self._last_audio_ts > 0.6
        n = len(self._levels)
        gap = WAVE_W / max(12, n)
        t = time.time()
        p.setPen(Qt.NoPen)
        for i in range(n):
            lvl = self._levels[i]
            if idle:
                lvl = 0.04 + 0.05 * (math.sin(t * 1.6 + i * 0.55) + 1) / 2
            h = max(2.0, lvl * WAVE_H * 1.35)
            wob = math.sin(t * 2.2 + i * 0.7) * 1.6
            x = cx + i * gap
            col = QColor(accent.name())
            col.setAlpha(int(68 + min(1.0, lvl * 2.2) * 165))
            p.setBrush(QBrush(col))
            p.drawRoundedRect(QRectF(x, cy - h / 2 - wob / 2,
                                     max(2.4, gap - 3.2), h),
                              2.0, 2.0)

    @staticmethod
    def _hex(p: QPainter, cx: float, cy: float, r: float, color: QColor,
             hatch: bool = True) -> None:
        path = QPainterPath()
        for k in range(6):
            ang = math.pi / 6 + k * math.pi / 3
            pt_x = cx + r * math.cos(ang)
            pt_y = cy + r * math.sin(ang)
            if k == 0:
                path.moveTo(pt_x, pt_y)
            else:
                path.lineTo(pt_x, pt_y)
        path.closeSubpath()
        if hatch:
            p.setPen(QPen(color, 1.6))
            p.setBrush(Qt.NoBrush)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(color))
        p.drawPath(path)

    # -------------------------------------------------------------- mouse
    def mousePressEvent(self, event) -> None:                # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_from = event.globalPosition().toPoint()
            self._own_pos = self.pos()
            self._dragging = False
        elif event.button() == Qt.RightButton:
            self._context_menu(event.globalPosition().toPoint())

    def mouseMoveEvent(self, event) -> None:                 # noqa: N802
        if event.buttons() & Qt.LeftButton:
            delta = event.globalPosition().toPoint() - self._drag_from
            if delta.manhattanLength() > 5:
                self._dragging = True
                self.move(self._own_pos + delta)

    def mouseReleaseEvent(self, event) -> None:              # noqa: N802
        if event.button() == Qt.LeftButton and not getattr(
                self, "_dragging", False) and self.on_click:
            self.on_click()
        if getattr(self, "_dragging", False):
            QSettings("JarvisNexus", "floating").setValue(
                "pos", f"{self.x()},{self.y()}")
        self._dragging = False

    def _context_menu(self, gpos) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:#07131c;color:#cfeeff;border:1px solid"
            " #1d5e6e;font-family:Consolas;} QMenu::item{padding:6px 18px;}"
            "QMenu::item:selected{background:#0d3540;}")
        menu.addAction("Open JARVIS", self.on_click)
        menu.addAction("Hide floating console", self.hide)
        menu.exec(gpos)

    def showEvent(self, event) -> None:                      # noqa: N802
        self.refresh_accent()
        super().showEvent(event)


class FloatingConsole:
    """Show / hide the Coucou-style bar. Lives on the window instance."""

    def __init__(self, on_summon=None) -> None:
        self._bar = FloatingBar(on_click=on_summon)
        self._visible = False

    # -- page sync -------------------------------------------------------
    def push_page(self, push) -> None:
        """Tell the page whether the in-window top panel is redundant."""
        try:
            push("floating", {"on": self._visible})
        except Exception:
            pass

    def show(self) -> None:
        self._bar.show()
        self._visible = True

    def hide(self) -> None:
        self._bar.hide()
        self._visible = False

    def toggle(self) -> None:
        if self._visible:
            self.hide()
        else:
            self.show()

    @property
    def visible(self) -> bool:
        return self._visible


def _demo() -> None:  # pragma: no cover - manual check
    """Standalone: python -m jarvis.ui.nexus.floating (visual smoke)."""
    import os
    from PySide6.QtWidgets import QApplication
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS",
                          "--no-sandbox --disable-gpu-sandbox")
    app = QApplication([])
    bar = FloatingBar(None)

    def fake_feed() -> None:
        states = iter(["LISTENING", "THINKING", "SPEAKING", "IDLE"])
        pt = 0.0

        def step() -> None:
            nonlocal pt
            pt += 0.05
            bar.handle_event("audio", {"level": abs(math.sin(pt)) * 0.8})
            if int(pt) % 3 == 0:
                bar.state_word = next(states).upper()

        t = QTimer(bar)
        t.timeout.connect(step)
        t.start(50)

    fake_feed()
    bar.show()
    app.exec()


if __name__ == "__main__":  # pragma: no cover
    _demo()
