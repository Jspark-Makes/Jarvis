"""Tests for confirmation-gated email sending."""

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from plugins import email_assistant


class EmailAssistantTests(unittest.TestCase):
    def test_send_waits_for_hud_confirmation_before_smtp(self):
        config = {
            "email": "jarvis@example.com",
            "password": "test-app-password",
            "smtp_server": "smtp.gmail.com",
            "port": 587,
        }
        confirmation = {}
        smtp_server = Mock()
        smtp_context = Mock()
        smtp_context.__enter__ = Mock(return_value=smtp_server)
        smtp_context.__exit__ = Mock(return_value=False)
        smtp_server.send_message.return_value = {}
        player = Mock()

        def request(key, title, detail, callback):
            confirmation.update(
                key=key, title=title, detail=detail, callback=callback,
            )
            return "[CONFIRMATION_PENDING]"

        with patch.object(email_assistant, "_load_config", return_value=config), \
                patch("core.confirm.request", side_effect=request), \
                patch.object(email_assistant.smtplib, "SMTP", return_value=smtp_context) as smtp:
            result = email_assistant.run({
                "action": "send",
                "to": "person@example.com",
                "subject": "Meeting",
                "body": "Tomorrow at 10.",
            }, player=player)

            self.assertEqual(result, "[CONFIRMATION_PENDING]")
            self.assertEqual(confirmation["key"], "email_send")
            self.assertIn("person@example.com", confirmation["detail"])
            self.assertIn("Tomorrow at 10.", confirmation["detail"])
            smtp.assert_not_called()

            sent_result = confirmation["callback"]()

        self.assertIn("successfully sent", sent_result)
        smtp.assert_called_once_with("smtp.gmail.com", 587, timeout=20)
        smtp_server.starttls.assert_called_once()
        smtp_server.login.assert_called_once_with(
            "jarvis@example.com", "test-app-password",
        )
        message = smtp_server.send_message.call_args.args[0]
        self.assertEqual(message["To"], "person@example.com")
        self.assertEqual(message["Subject"], "Meeting")
        self.assertIn("Tomorrow at 10.", message.get_content())

    def test_send_refuses_multiple_or_header_injected_recipients(self):
        for recipient in (
            "one@example.com, two@example.com",
            "person@example.com\r\nBcc: other@example.com",
        ):
            with self.subTest(recipient=recipient), \
                    patch.object(email_assistant, "_load_config", return_value={
                        "email": "jarvis@example.com",
                        "password": "test-app-password",
                    }), \
                    patch("core.confirm.request") as confirm_request, \
                    patch.object(email_assistant.smtplib, "SMTP") as smtp:
                result = email_assistant.run({
                    "action": "send",
                    "to": recipient,
                    "subject": "Hello",
                    "body": "Message",
                })

                self.assertIn("Could not prepare", result)
                confirm_request.assert_not_called()
                smtp.assert_not_called()

    def test_send_reports_missing_setup_without_attempting_mail(self):
        with patch.object(email_assistant, "_load_config", return_value={}), \
                patch("core.confirm.request") as confirm_request, \
                patch.object(email_assistant.smtplib, "SMTP") as smtp:
            result = email_assistant.run({
                "action": "send",
                "to": "person@example.com",
                "body": "Message",
            })

        self.assertIn("not configured", result)
        confirm_request.assert_not_called()
        smtp.assert_not_called()


if __name__ == "__main__":
    unittest.main()
