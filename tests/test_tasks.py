"""Regression tests for the background task registry."""

from __future__ import annotations

import threading
import time
import unittest
from unittest.mock import patch

from core import tasks


class BackgroundTaskTests(unittest.TestCase):
    def setUp(self):
        tasks.reset()
        monitor = patch("core.selfcheck.monitor.capture_exception")
        monitor.start()
        self.addCleanup(monitor.stop)

    def tearDown(self):
        tasks.reset()

    def _wait_for_state(self, task_id: str, state: str, timeout: float = 2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            task = next(
                (item for item in tasks.list_tasks() if item["id"] == task_id),
                None,
            )
            if task and task["state"] == state:
                return task
            time.sleep(0.01)
        self.fail(f"Task {task_id} did not reach state {state!r}")

    def test_successful_result_starting_with_failed_is_not_a_failure(self):
        task_id = tasks.run_task(
            "Successful task",
            lambda _cancel: "failed validation was repaired",
            speak_on_done=False,
        )

        task = self._wait_for_state(task_id, "done")

        self.assertEqual(task["result"], "failed validation was repaired")

    def test_exception_is_reported_as_failed(self):
        task_id = tasks.run_task(
            "Failing task",
            lambda _cancel: (_ for _ in ()).throw(ValueError("broken")),
            speak_on_done=False,
        )

        task = self._wait_for_state(task_id, "failed")

        self.assertEqual(task["result"], "failed: broken")

    def test_estimate_and_remaining_time_are_included_in_snapshots(self):
        started = threading.Event()
        release = threading.Event()
        task_id = tasks.run_task(
            "Estimated task",
            lambda _cancel: (started.set(), release.wait(2), "done")[-1],
            estimated_seconds=60,
            speak_on_done=False,
        )
        self.assertTrue(started.wait(2))
        running = next(task for task in tasks.list_tasks() if task["id"] == task_id)
        self.assertEqual(running["estimated_seconds"], 60)
        self.assertGreater(running["eta_timestamp"], time.time())
        self.assertGreaterEqual(running["remaining_seconds"], 0)
        self.assertIn("estimated 1 min", tasks.status_text())
        release.set()
        finished = self._wait_for_state(task_id, "done")
        self.assertIsNone(finished["eta_timestamp"])
        self.assertEqual(finished["remaining_seconds"], 0)

    def test_estimates_are_validated(self):
        for estimate in (0, -1, "not a number"):
            with self.subTest(estimate=estimate), self.assertRaises(ValueError):
                tasks.run_task("Invalid estimate", lambda _cancel: "done",
                               estimated_seconds=estimate)

    def test_reset_cancels_worker_and_discards_late_completion(self):
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        observed_cancel = []

        def job(cancel_event):
            started.set()
            release.wait(2)
            observed_cancel.append(cancel_event.is_set())
            finished.set()
            return "late result"

        task_id = tasks.run_task("Reset race", job, speak_on_done=False)
        self.assertTrue(started.wait(2))

        tasks.reset()
        release.set()

        self.assertTrue(finished.wait(2))
        self.assertEqual(observed_cancel, [True])
        self.assertEqual(tasks.list_tasks(), [])

    def test_only_last_fifty_completed_tasks_are_retained(self):
        for index in range(55):
            task_id = tasks.run_task(
                f"Task {index}",
                lambda _cancel: "done",
                speak_on_done=False,
            )
            self._wait_for_state(task_id, "done")

        retained = tasks.list_tasks()

        self.assertEqual(len(retained), 50)
        self.assertEqual(retained[0]["name"], "Task 54")
        self.assertEqual(retained[-1]["name"], "Task 5")


if __name__ == "__main__":
    unittest.main()
