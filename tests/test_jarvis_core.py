"""Focused tests for the independent JARVIS Core V1."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from jarvis_core.backend.api import create_app
from jarvis_core.core.brain import Brain
from jarvis_core.interface.service import JarvisService
from jarvis_core.memory.store import MemoryStore
from jarvis_core.tools import duplicates


class JarvisCoreTests(unittest.TestCase):
    def test_offline_status_turn_does_not_require_model(self) -> None:
        brain = Brain(store=MemoryStore(":memory:"), offline_only=True)
        turn = brain.ask("system status")

        self.assertTrue(turn.reply)
        self.assertTrue(turn.source.startswith("tool:"))
        self.assertIsNone(turn.failure)

    def test_memory_redacts_and_persists_conversation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = MemoryStore(Path(directory) / "memory.db")
            store.add_turn("test", "user", "My key is sk-ABC123456789012345678")

            rows = store.history("test", limit=10)
            self.assertEqual(len(rows), 1)
            self.assertIn("[REDACTED", rows[0]["content"])
            self.assertNotIn("sk-ABC", rows[0]["content"])

    def test_duplicate_finder_finds_content_hash_matches_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.bin").write_bytes(b"duplicate-content")
            (root / "b.bin").write_bytes(b"duplicate-content")
            (root / "c.bin").write_bytes(b"different-content")

            result = duplicates.find_duplicates(root, min_size=1)

            self.assertTrue(result["ok"])
            self.assertEqual(result["group_count"], 1)
            self.assertEqual(len(result["groups"][0]["duplicates"]), 1)

    def test_service_creates_and_updates_persistent_task(self) -> None:
        store = MemoryStore(":memory:")
        service = JarvisService(store=store, offline_only=True)

        created = service.create_task(
            "repair", "Diagnose crash", detail="Collect logs",
        )
        updated = service.update_task(
            created["id"], status="running", detail="Running diagnostics",
        )

        self.assertEqual(created["status"], "pending")
        self.assertEqual(updated["status"], "running")
        self.assertEqual(updated["detail"], "Running diagnostics")
        self.assertEqual(len(service.tasks()), 1)

    def test_core_http_health_and_task_api(self) -> None:
        store = MemoryStore(":memory:")
        client = TestClient(create_app(JarvisService(
            store=store, offline_only=True,
        )))

        health = client.get("/api/core/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["ok"])

        created = client.post("/api/core/tasks", json={
            "kind": "test",
            "title": "HTTP task",
            "detail": "Created through the Core API",
        })
        self.assertEqual(created.status_code, 200)
        task_id = created.json()["id"]

        updated = client.patch(f"/api/core/tasks/{task_id}", json={
            "status": "done",
            "detail": "Verified",
        })
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["status"], "done")


if __name__ == "__main__":
    unittest.main()
