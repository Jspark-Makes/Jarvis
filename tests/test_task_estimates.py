from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core import tools_dispatch
from memory import db_manager
from plugins import task_project_manager


class PersistentTaskEstimateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path_patch = patch.object(db_manager, "DB_PATH", Path(self.temp.name) / "tasks.db")
        self.path_patch.start()
        db_manager.init_db()

    def tearDown(self):
        self.path_patch.stop()
        self.temp.cleanup()

    def test_task_estimate_is_saved_and_returned(self):
        created = db_manager.add_task("Prepare briefing", estimated_minutes=45)
        self.assertEqual(created["estimated_minutes"], 45)
        self.assertEqual(db_manager.list_tasks()[0]["estimated_minutes"], 45)

    def test_invalid_estimates_are_rejected(self):
        for estimate in (0, -5, 100_801, "later"):
            with self.subTest(estimate=estimate), self.assertRaises(ValueError):
                db_manager.add_task("Bad estimate", estimated_minutes=estimate)

    def test_existing_task_table_is_migrated_without_losing_rows(self):
        conn = db_manager.get_connection()
        try:
            conn.execute("DROP TABLE tasks")
            conn.execute(
                "CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT, description TEXT, "
                "priority TEXT, due_date TEXT, status TEXT, created_at TEXT, "
                "category TEXT, tags TEXT)"
            )
            conn.execute(
                "INSERT INTO tasks (title, description, priority, due_date, status) "
                "VALUES ('Legacy', '', 'Medium', '', 'Pending')"
            )
            conn.commit()
        finally:
            conn.close()
        db_manager.init_db()
        legacy = db_manager.list_tasks()[0]
        self.assertEqual(legacy["title"], "Legacy")
        self.assertEqual(legacy["estimated_minutes"], 30)

    def test_plugin_uses_and_reports_the_estimate(self):
        result = task_project_manager.run({
            "action": "add_task",
            "title": "Review code",
            "estimated_minutes": 75,
        })
        self.assertIn("estimated 75 minutes", result)
        listing = task_project_manager.run({"action": "list_tasks"})
        self.assertIn("Est. 75 min", listing)

    def test_long_tool_estimates_and_plan_totals(self):
        self.assertEqual(tools_dispatch._estimated_tool_seconds("image_creator", {}), 120)
        self.assertEqual(
            tools_dispatch._estimated_tool_seconds("agent_task", {
                "steps": [{"tool": "disk_map"}, {"tool": "web_search"}],
            }),
            180,
        )

    def test_long_work_is_queued_with_an_estimate_and_pushed_to_the_hud(self):
        host = Mock()
        with (
            patch("core.tasks.run_task", return_value="job123") as start,
            patch("core.tasks.list_tasks", return_value=[
                {"id": "job123", "name": "Research", "estimated_seconds": 60},
            ]),
        ):
            result = tools_dispatch._start_background_tool(
                host, "web_search", {"query": "latest space launch", "mode": "research"}
            )
        self.assertIn("[BACKGROUND]", result)
        self.assertIn("1 min", result)
        self.assertEqual(start.call_args.kwargs["estimated_seconds"], 60)
        host.ui.eval_js.assert_called_once()
        self.assertIn("job123", host.ui.eval_js.call_args.args[0])

    def test_full_background_queue_does_not_fall_back_to_blocking_work(self):
        with patch("core.tasks.run_task", return_value=""):
            result = tools_dispatch._start_background_tool(
                Mock(), "image_creator", {"prompt": "A small orange cat"}
            )
        self.assertEqual(result, "")

    def test_text_to_image_ignores_non_image_or_unrequested_attachments(self):
        host = Mock()
        host.ui.current_file = r"C:\Users\test\brief.pdf"
        with patch("actions.image_creator.create_image", return_value="created") as create:
            tools_dispatch._run_background_action(
                host, "image_creator", {"prompt": "A small orange cat"}, None
            )
        self.assertNotIn("reference_image", create.call_args.kwargs["parameters"])

        host.ui.current_file = r"C:\Users\test\reference.png"
        with patch("actions.image_creator.create_image", return_value="created") as create:
            tools_dispatch._run_background_action(
                host, "image_creator", {"prompt": "A small orange cat"}, None
            )
        self.assertNotIn("reference_image", create.call_args.kwargs["parameters"])

    def test_image_edit_uses_the_attached_image_as_reference(self):
        host = Mock()
        host.ui.current_file = r"C:\Users\test\reference.webp"
        with patch("actions.image_creator.create_image", return_value="edited") as create:
            tools_dispatch._run_background_action(
                host,
                "image_creator",
                {"prompt": "Turn this photo into a watercolor painting"},
                None,
            )
        self.assertEqual(
            create.call_args.kwargs["parameters"]["reference_image"],
            host.ui.current_file,
        )

    def test_task_board_has_background_eta_and_persistent_estimates(self):
        source = (Path(__file__).resolve().parent.parent / "web_ui" / "index.html").read_text(
            encoding="utf-8"
        )
        self.assertIn("window.pySetBackgroundTasks = function(tasks)", source)
        self.assertIn("remaining_seconds", source)
        self.assertIn("task.estimated_minutes || 30", source)
        self.assertIn("requestBackgroundTasks", source)


if __name__ == "__main__":
    unittest.main()
