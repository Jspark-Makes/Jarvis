from __future__ import annotations

import importlib.util
import math
import time

from PySide6.QtCore import QThread, Signal, QObject


def smooth_point(previous: tuple[float, float] | None,
                 current: tuple[float, float], amount: float = .4
                 ) -> tuple[float, float]:
    """Light EMA filtering for cursor control; retain responsiveness."""
    x, y = float(current[0]), float(current[1])
    if previous is None:
        return x, y
    amount = max(.05, min(.95, float(amount)))
    return (previous[0] + (x - previous[0]) * amount,
            previous[1] + (y - previous[1]) * amount)


def swipe_direction(start_x: float, end_x: float, duration: float) -> str | None:
    """Accept a deliberate horizontal hand movement within a short time window."""
    if not .08 <= duration <= .60 or abs(end_x - start_x) < .22:
        return None
    return "swipe_right" if end_x > start_x else "swipe_left"


def classify_landmarks(points: list[tuple[float, float]]) -> str | None:
    """Classify a single normalized MediaPipe hand landmark set."""
    if len(points) < 21:
        return None
    extended = [points[tip][1] < points[pip][1]
                for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18))]
    thumb_extended = abs(points[4][0] - points[2][0]) > .08
    palm = math.dist(points[5], points[17])
    pinch = math.dist(points[4], points[8]) < max(.035, palm * .28)
    if pinch:
        return "pinch"
    if all(extended):
        return "open_palm"
    if extended[0] and not any(extended[1:]):
        return "point"
    if thumb_extended and not any(extended) and points[4][1] < points[2][1]:
        return "thumbs_up"
    if not any(extended) and not thumb_extended:
        return "closed_hand"
    return None


class _GestureWorker(QThread):
    status = Signal(str)
    gesture = Signal(str, float, float)

    def __init__(self) -> None:
        super().__init__()
        self._stopping = False

    def stop(self) -> None:
        self._stopping = True

    def run(self) -> None:
        capture = None
        hands = None
        try:
            import cv2
            import mediapipe as mp
            hands = mp.solutions.hands.Hands(
                static_image_mode=False, max_num_hands=1,
                model_complexity=0, min_detection_confidence=.62,
                min_tracking_confidence=.55)
            capture = cv2.VideoCapture(0)
            if not capture.isOpened():
                self.status.emit("Camera not available. JARVIS did not receive a camera frame.")
                return
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, 320)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 240)
            self.status.emit("active")
            last_kind = None
            candidate_kind = None
            candidate_frames = 0
            last_emit = 0.0
            swipe_anchor_x = None
            swipe_anchor_time = 0.0
            cursor_point = None
            while not self._stopping:
                ok, frame = capture.read()
                if not ok:
                    self.status.emit("Camera stream ended.")
                    break
                frame = cv2.resize(frame, (320, 240), interpolation=cv2.INTER_AREA)
                result = hands.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                now = time.monotonic()
                if not result.multi_hand_landmarks:
                    last_kind = None
                    candidate_kind = None
                    candidate_frames = 0
                    swipe_anchor_x = None
                    time.sleep(.025)
                    continue
                landmarks = result.multi_hand_landmarks[0].landmark
                points = [(float(p.x), float(p.y)) for p in landmarks]
                kind = classify_landmarks(points)
                if kind == candidate_kind:
                    candidate_frames += 1
                else:
                    candidate_kind = kind
                    candidate_frames = 1
                stable_kind = kind if candidate_frames >= 2 else None
                cursor_point = smooth_point(cursor_point, (points[8][0], points[8][1]))
                center = points[9][0]
                if swipe_anchor_x is None or now - swipe_anchor_time > .60:
                    swipe_anchor_x, swipe_anchor_time = center, now
                swipe = swipe_direction(swipe_anchor_x, center, now - swipe_anchor_time)
                if swipe and now - last_emit > .7:
                    self.gesture.emit(swipe, *cursor_point)
                    last_emit = now
                    swipe_anchor_x, swipe_anchor_time = center, now
                    continue
                if stable_kind == "point" and now - last_emit > .09:
                    self.gesture.emit(stable_kind, *cursor_point)
                    last_emit = now
                elif stable_kind and stable_kind != last_kind and now - last_emit > .30:
                    self.gesture.emit(stable_kind, *cursor_point)
                    last_kind, last_emit = stable_kind, now
                elif stable_kind is None:
                    last_kind = None
                time.sleep(.025)
        except Exception as exc:
            self.status.emit(f"Gesture tracking stopped: {exc}")
        finally:
            if hands:
                try:
                    hands.close()
                except Exception:
                    pass
            if capture:
                try:
                    capture.release()
                except Exception:
                    pass
            self.status.emit("stopped")


class GestureAdapter(QObject):
    """Explicit-opt-in, in-memory webcam gesture adapter for the launcher."""
    statusChanged = Signal(str)
    gestureDetected = Signal(str, float, float)

    def __init__(self) -> None:
        super().__init__()
        self.worker: _GestureWorker | None = None
        self.active = False
        self.starting = False
        self.stopping = False
        self.last_error = ""

    @staticmethod
    def availability() -> tuple[bool, str]:
        if importlib.util.find_spec("cv2") is None:
            return False, "OpenCV is not installed. Camera remains off."
        if importlib.util.find_spec("mediapipe") is None:
            return False, "MediaPipe hand tracking is not installed. Camera remains off."
        return True, "Gesture tracking is available."

    def start(self) -> tuple[bool, str]:
        available, message = self.availability()
        if not available:
            return False, message
        if self.worker and self.worker.isRunning():
            return True, ("Gesture tracking is stopping." if self.stopping else
                          "Gesture tracking is already starting or active.")
        self.last_error = ""
        self.starting = True
        self.stopping = False
        self.worker = _GestureWorker()
        self.worker.status.connect(self._on_status)
        self.worker.gesture.connect(self.gestureDetected)
        self.worker.start()
        return True, "Starting camera and hand tracking."

    def _on_status(self, status: str) -> None:
        if status == "active":
            self.active = True
            self.starting = False
            self.stopping = False
        elif status == "stopped":
            self.active = False
            self.starting = False
            self.stopping = False
        elif status.startswith(("Camera", "Gesture tracking stopped")):
            self.last_error = status
            self.active = False
            self.starting = False
        self.statusChanged.emit(status)

    def stop(self) -> None:
        if self.worker and self.worker.isRunning():
            self.stopping = True
            self.active = False
            self.worker.stop()
            self.statusChanged.emit("stopping")
        else:
            self.active = self.starting = self.stopping = False

