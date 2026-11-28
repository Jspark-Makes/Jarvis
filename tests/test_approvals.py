"""Tests for jarvis/security/approvals.py and its integration with core/confirm.py.

These are the security properties the product requires:
  * a token is unguessable and single-use;
  * a token is bound to ONE action and ONE set of arguments;
  * an expired token is refused;
  * the model cannot mint one — nothing under actions/ or plugins/ even imports
    the mint path;
  * core/confirm.request() hands the UI a token, and resolve() refuses to run
    the action if the button press does not carry it.
"""
from __future__ import annotations

import re
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core import confirm
from jarvis.security import approvals

ROOT = Path(__file__).resolve().parent.parent


class TokenTests(unittest.TestCase):
    def setUp(self):
        approvals.reset_for_tests()
        self.addCleanup(approvals.reset_for_tests)

    def test_token_is_long_and_random(self):
        first = approvals.mint("shutdown")
        second = approvals.mint("shutdown")
        self.assertEqual(len(first.token), 64)          # 32 bytes, hex
        self.assertNotEqual(first.token, second.token)

    def test_valid_token_is_accepted_once(self):
        token = approvals.mint("shutdown", {"force": False}).token
        self.assertEqual(approvals.check(token, "shutdown", {"force": False})[0], True)
        # Single use: the second attempt must fail.
        ok, reason = approvals.check(token, "shutdown", {"force": False})
        self.assertFalse(ok)
        self.assertIn("already used", reason)

    def test_token_for_a_different_action_is_refused(self):
        token = approvals.mint("shutdown").token
        ok, reason = approvals.check(token, "restart")
        self.assertFalse(ok)
        self.assertIn("issued for 'shutdown'", reason)

    def test_token_with_different_arguments_is_refused(self):
        token = approvals.mint("file_delete", {"path": "a.txt"}).token
        ok, reason = approvals.check(token, "file_delete", {"path": "b.txt"})
        self.assertFalse(ok)
        self.assertIn("different arguments", reason)

    def test_digest_is_order_independent(self):
        self.assertEqual(approvals.digest_of("x", {"a": 1, "b": 2}),
                         approvals.digest_of("x", {"b": 2, "a": 1}))

    def test_expired_token_is_refused(self):
        token = approvals.mint("shutdown", ttl=0.01).token
        time.sleep(0.05)
        ok, reason = approvals.check(token, "shutdown")
        self.assertFalse(ok)
        self.assertIn("expired", reason)

    def test_unknown_token_is_refused(self):
        ok, reason = approvals.check("not-a-real-token", "shutdown")
        self.assertFalse(ok)
        self.assertIn("unknown", reason)

    def test_empty_token_is_refused(self):
        ok, reason = approvals.check("", "shutdown")
        self.assertFalse(ok)
        self.assertIn("no approval token", reason)

    def test_revoke_kills_a_pending_token(self):
        token = approvals.mint("shutdown").token
        self.assertTrue(approvals.revoke(token))
        self.assertFalse(approvals.check(token, "shutdown")[0])

    def test_session_scope_stays_valid(self):
        token = approvals.mint("volume_set", {"level": 10}, scope="session").token
        self.assertTrue(approvals.check(token, "volume_set", {"level": 10})[0])
        self.assertTrue(approvals.check(token, "volume_set", {"level": 10})[0])

    def test_peek_does_not_spend(self):
        token = approvals.mint("shutdown").token
        self.assertTrue(approvals.check(token, "shutdown", consume=False)[0])
        self.assertTrue(approvals.check(token, "shutdown")[0])

    def test_require_raises_permission_error(self):
        with self.assertRaises(PermissionError):
            approvals.require("bogus", "shutdown")


class ModelCannotMintTests(unittest.TestCase):
    """The minting path must not be reachable from tool code."""

    def test_no_tool_or_plugin_imports_the_mint_path(self):
        offenders = []
        for folder in ("actions", "plugins"):
            for path in (ROOT / folder).glob("*.py"):
                text = path.read_text(encoding="utf-8", errors="ignore")
                if re.search(r"approvals\.(mint|revoke)\s*\(", text):
                    offenders.append(f"{folder}/{path.name}")
        self.assertEqual(offenders, [],
                         "tool code must never mint or revoke approvals: " + ", ".join(offenders))

    def test_confirm_is_the_only_core_module_that_mints(self):
        offenders = []
        for path in (ROOT / "core").glob("*.py"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "approvals.mint(" in text and path.name != "confirm.py":
                offenders.append(path.name)
        self.assertEqual(offenders, [], offenders)


class ConfirmGateIntegrationTests(unittest.TestCase):
    def setUp(self):
        approvals.reset_for_tests()
        self.addCleanup(approvals.reset_for_tests)
        self.shown = []
        self.tokens = []
        self.logs = []
        confirm._pending = None
        confirm.bind(
            show=lambda title, detail: self.shown.append((title, detail)),
            hide=lambda: None,
            log=self.logs.append,
            token=self.tokens.append,
        )
        self.addCleanup(lambda: confirm.bind(None, None, None, None))

    def _request(self, ran: list):
        return confirm.request("shutdown", "Shut down", "The machine will power off",
                               lambda: ran.append("run") or "done")

    def test_request_mints_and_hands_over_a_token(self):
        message = self._request([])
        self.assertEqual(len(self.tokens), 1)
        self.assertEqual(len(self.tokens[0]), 64)
        self.assertEqual(len(self.shown), 1)
        self.assertIn("CONFIRMATION_PENDING", message)

    def test_confirm_with_the_right_token_runs_the_action(self):
        ran: list = []
        self._request(ran)
        confirm.resolve(True, token=self.tokens[0])
        # resolve() runs the action on a worker thread.
        for _ in range(100):
            if ran:
                break
            time.sleep(0.01)
        self.assertEqual(ran, ["run"])

    def test_confirm_without_a_token_does_nothing(self):
        ran: list = []
        self._request(ran)
        confirm.resolve(True)                       # no token at all
        time.sleep(0.1)
        self.assertEqual(ran, [])
        self.assertTrue(any("refused" in line.lower() for line in self.logs), self.logs)

    def test_confirm_with_a_forged_token_does_nothing(self):
        ran: list = []
        self._request(ran)
        confirm.resolve(True, token="0" * 64)
        time.sleep(0.1)
        self.assertEqual(ran, [])

    def test_cancel_revokes_the_token(self):
        self._request([])
        token = self.tokens[0]
        confirm.resolve(False, token=token)
        self.assertFalse(approvals.check(token, "shutdown")[0])

    def test_a_second_request_while_one_is_pending_is_refused(self):
        self._request([])
        message = self._request([])
        self.assertIn("already pending", message)
        # And the superseded token was revoked, so only one is live.
        self.assertEqual(len(approvals.pending()), 1)


if __name__ == "__main__":
    unittest.main()
