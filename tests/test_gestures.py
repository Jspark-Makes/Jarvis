from __future__ import annotations

import unittest

from launcher.gestures import (
    GestureAdapter, classify_landmarks, smooth_point, swipe_direction,
)


def hand_points() -> list[tuple[float, float]]:
    points = [(0.5, 0.5)] * 21
    points[5] = (0.4, 0.5)
    points[17] = (0.6, 0.5)
    return points


class GestureClassificationTests(unittest.TestCase):
    def test_pointer_smoothing_dampens_jitter_without_sticking(self):
        self.assertEqual(smooth_point(None, (0.2, 0.4)), (0.2, 0.4))
        actual = smooth_point((0.2, 0.4), (0.8, 0.4))
        self.assertAlmostEqual(actual[0], 0.44)
        self.assertAlmostEqual(actual[1], 0.4)

    def test_swipes_need_clear_horizontal_motion_in_a_short_window(self):
        self.assertEqual(swipe_direction(.2, .5, .25), "swipe_right")
        self.assertEqual(swipe_direction(.7, .4, .25), "swipe_left")
        self.assertIsNone(swipe_direction(.2, .3, .25))
        self.assertIsNone(swipe_direction(.2, .6, .9))

    def test_open_palm(self):
        points = hand_points()
        points[4] = (0.2, 0.3)
        for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
            points[pip] = (0.5, 0.4)
            points[tip] = (0.5, 0.2)
        self.assertEqual(classify_landmarks(points), "open_palm")

    def test_pinch(self):
        points = hand_points()
        points[4], points[8] = (0.48, 0.2), (0.5, 0.2)
        self.assertEqual(classify_landmarks(points), "pinch")

    def test_point(self):
        points = hand_points()
        points[6], points[8] = (0.5, 0.4), (0.5, 0.2)
        for tip, pip in ((12, 10), (16, 14), (20, 18)):
            points[pip] = (0.5, 0.4)
            points[tip] = (0.5, 0.6)
        self.assertEqual(classify_landmarks(points), "point")

    def test_closed_hand(self):
        points = hand_points()
        for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
            points[pip] = (0.5, 0.4)
            points[tip] = (0.5, 0.6)
        self.assertEqual(classify_landmarks(points), "closed_hand")

    def test_incomplete_landmarks_are_ignored(self):
        self.assertIsNone(classify_landmarks([(0.5, 0.5)] * 10))

    def test_unavailable_tracker_does_not_open_camera(self):
        adapter = GestureAdapter()
        available, _ = adapter.availability()
        if available:
            self.skipTest("Tracker is installed in this environment.")
        started, message = adapter.start()
        self.assertFalse(started)
        self.assertIn("Camera remains off", message)
        self.assertIsNone(adapter.worker)


if __name__ == "__main__":
    unittest.main()
