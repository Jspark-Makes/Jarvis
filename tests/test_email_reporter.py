import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from core.selfcheck import email_reporter


class _FakeSMTP:
    sent = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def ehlo(self):
        pass

    def starttls(self, **_kwargs):
        pass

    def login(self, *_args):
        pass

    def send_message(self, message, **_kwargs):
        self.sent = message


class EmailReporterTests(unittest.TestCase):
    def test_sends_only_redacted_error_summary(self):
        fake = _FakeSMTP()
        with patch.object(email_reporter, "_mail_config", return_value={
                "email": "sender@example.com", "password": "secret",
                "smtp_server": "smtp.example.com", "port": 587}), \
             patch.object(email_reporter, "_settings", return_value={
                "recipient": "owner@example.com"}), \
             patch.object(email_reporter.smtplib, "SMTP", return_value=fake):
            self.assertTrue(email_reporter._send({
                "component": "voice", "severity": "high", "ts": 1,
                "message": "Microphone stream failed", "diagnostics": "private traceback",
            }))
        self.assertEqual(fake.sent["To"], "owner@example.com")
        body = fake.sent.get_content()
        self.assertIn("Microphone stream failed", body)
        self.assertNotIn("private traceback", body)
        self.assertNotIn("secret", body)

    def test_feedback_email_uses_feedback_subject_and_content(self):
        fake = _FakeSMTP()
        with patch.object(email_reporter, "_mail_config", return_value={
                "email": "sender@example.com", "password": "secret",
                "smtp_server": "smtp.example.com", "port": 587}), \
             patch.object(email_reporter, "_settings", return_value={
                "recipient": "owner@example.com"}), \
             patch.object(email_reporter.smtplib, "SMTP", return_value=fake):
            self.assertTrue(email_reporter._send({
                "component": "feedback", "severity": "low", "ts": 1,
                "message": "Please improve voice controls.",
            }))
        self.assertEqual(fake.sent["Subject"], "Neo feedback")
        self.assertIn("Please improve voice controls.", fake.sent.get_content())
        self.assertIn("only the feedback text", fake.sent.get_content())

    def test_missing_smtp_credentials_never_sends(self):
        with patch.object(email_reporter, "_mail_config", return_value={}), \
             patch.object(email_reporter, "_settings", return_value={"recipient": "owner@example.com"}), \
             patch.object(email_reporter, "_persist_pending") as persist, \
             patch.object(email_reporter.smtplib, "SMTP") as smtp:
            self.assertFalse(email_reporter._send({"message": "test"}))
        smtp.assert_not_called()
        persist.assert_called_once()

    def test_failed_mail_is_queued_locally_without_diagnostics(self):
        event = {"error_id": "id-1", "component": "voice", "severity": "high",
                 "message": "Audio failed", "diagnostics": "private traceback"}
        with TemporaryDirectory() as folder:
            target = Path(folder) / "pending.jsonl"
            with patch.object(email_reporter, "_mail_config", return_value={
                    "email": "sender@example.com", "password": "secret",
                    "smtp_server": "smtp.example.com", "port": 587}), \
                 patch.object(email_reporter, "_settings", return_value={
                    "recipient": "owner@example.com"}), \
                 patch.object(email_reporter, "_pending_path", return_value=target), \
                 patch.object(email_reporter.smtplib, "SMTP", side_effect=OSError("offline")):
                self.assertFalse(email_reporter._send(event))
            saved = target.read_text(encoding="utf-8")
            self.assertIn('"error_id": "id-1"', saved)
            self.assertNotIn("private traceback", saved)
            self.assertNotIn("secret", saved)


if __name__ == "__main__":
    unittest.main()
