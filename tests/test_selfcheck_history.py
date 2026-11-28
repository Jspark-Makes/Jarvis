import tempfile
import unittest
from pathlib import Path
from jarvis_core.memory.store import MemoryStore


class RepairHistoryTests(unittest.TestCase):
    def test_records_updates_and_deletes_repair_events(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MemoryStore(Path(folder) / "test.db")
            store.record_repair_event({
                "error_id": "event-1", "ts": 1.0, "category": "runtime",
                "severity": "high", "component": "test", "message": "failure",
                "diagnostics": "trace",
            })
            self.assertTrue(store.update_repair_event(
                "event-1", status="verified", diagnosis="checked",
                tests=[{"name": "compile", "ok": True}],
            ))
            rows = store.repair_history()
            self.assertEqual(rows[0]["status"], "verified")
            self.assertEqual(rows[0]["tests"], [{"name": "compile", "ok": True}])
            self.assertEqual(store.delete_repair_history("event-1"), 1)
            self.assertEqual(store.repair_history(), [])
            store.close()


if __name__ == "__main__":
    unittest.main()
