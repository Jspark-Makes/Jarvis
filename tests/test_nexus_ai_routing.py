from __future__ import annotations

import threading
import unittest
from unittest.mock import patch

from intelligence.types import ChatResult
from jarvis.ui.nexus import service


class _RouterStub:
    def __init__(self, provider: str = "ollama", model: str = "local") -> None:
        self.provider = provider
        self.model = model
        self.online = None

    def stream(self, _request, on_token, stop_event, on_provider):
        on_provider(self.provider, self.model)
        on_token("local answer")
        return ChatResult("local answer", self.provider, self.model)


class NexusAIRoutingTests(unittest.TestCase):
    def test_gemini_uses_valid_deadline_without_slowing_other_providers(self):
        gemini = type("Provider", (), {"id": "gemini", "timeout": 5.0})()
        openai = type("Provider", (), {"id": "openai", "timeout": 60.0})()
        service._configure_request_timeout(gemini, online=True)
        service._configure_request_timeout(openai, online=True)
        self.assertEqual(gemini.timeout, 15.0)
        self.assertEqual(openai.timeout, 5.0)

    def test_connectivity_probe_accepts_any_supported_cloud_host(self):
        attempts = []
        class Success:
            def __enter__(self): return self
            def __exit__(self, *_): return False
        def connect(address, timeout):
            attempts.append(address[0])
            if address[0] == "api.openai.com":
                return Success()
            raise OSError("provider host unavailable")
        with patch("jarvis.ui.nexus.service.socket.create_connection", side_effect=connect):
            self.assertTrue(service._ConnectivityMonitor.probe(timeout=5))
        self.assertEqual(attempts[-1], "api.openai.com")

    def test_connectivity_probe_reports_offline_when_all_cloud_hosts_fail(self):
        with patch("jarvis.ui.nexus.service.socket.create_connection", side_effect=OSError("blocked")):
            self.assertFalse(service._ConnectivityMonitor.probe(timeout=5))

    def _chat(self, events):
        patcher = patch.object(service._ConnectivityMonitor, "_run",
                               lambda monitor: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        probe = patch.object(service._ConnectivityMonitor, "probe",
                             return_value=False)
        probe.start()
        self.addCleanup(probe.stop)
        chat = service._Chat(lambda event, data: events.append((event, data)))
        self.addCleanup(chat.close)
        return chat

    def test_offline_automatic_mode_selects_only_the_local_route(self):
        events = []
        chat = self._chat(events)
        router = _RouterStub()
        with patch.object(chat, "_settings_and_preferences",
                          return_value=(None, {"mode": "automatic"})), \
                patch.object(chat, "_router", return_value=router) as build:
            result = chat.send({"text": "hello"})
        build.assert_called_once_with(False, "automatic", {"mode": "automatic"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["provider"], "ollama")
        self.assertIn(("provider.status", unittest.mock.ANY), events)
        self.assertEqual(chat.provider_status, "OFFLINE — OLLAMA")

    def test_stream_renders_first_token_immediately_and_flushes_complete_reply(self):
        events = []
        chat = self._chat(events)

        class TokenBurstRouter:
            def stream(self, _request, on_token, _stop_event, on_provider):
                on_provider("ollama", "local")
                on_token("Quick")
                first_visible = any(
                    event == "chat.delta" and data.get("text") == "Quick"
                    for event, data in events)
                on_token(" answer")
                self.first_visible_was_immediate = first_visible
                return ChatResult("Quick answer", "ollama", "local")

        router = TokenBurstRouter()
        with patch.object(chat, "_settings_and_preferences",
                          return_value=(None, {"mode": "automatic"})), \
                patch.object(chat, "_router", return_value=router):
            result = chat.send({"text": "hello"})

        self.assertTrue(result["ok"], result)
        self.assertTrue(router.first_visible_was_immediate)
        deltas = [data["text"] for event, data in events if event == "chat.delta"]
        self.assertEqual(deltas[0], "Quick")
        self.assertEqual(deltas[-1], "Quick answer")

    def test_nvidia_manual_mode_selects_the_nvidia_provider(self):
        events = []
        chat = self._chat(events)
        chat._monitor.online = lambda: True
        router = _RouterStub(provider="nvidia", model="nim-test")
        prefs = {"mode": "nvidia", "nvidia_model": "nim-test"}
        with patch.object(chat, "_settings_and_preferences",
                          return_value=(None, prefs)), \
                patch.object(chat, "_router", return_value=router) as build:
            result = chat.send({"text": "Explain this briefly."})
        build.assert_called_once_with(True, "nvidia", prefs)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["provider"], "nvidia")
        self.assertEqual(chat.provider_status, "NVIDIA NIM — MANUAL MODE")

    def test_nvidia_manual_mode_fails_clearly_when_offline(self):
        chat = self._chat([])
        chat._monitor.online = lambda: False
        with patch.object(chat, "_settings_and_preferences",
                          return_value=(None, {"mode": "nvidia"})), \
                patch.object(chat, "_router") as build:
            result = chat.send({"text": "Explain this briefly."})
        self.assertFalse(result["ok"])
        self.assertIn("NVIDIA NIM mode requires an internet connection", result["error"])
        build.assert_not_called()

    def test_local_voice_uses_offline_core_tool_before_ollama(self):
        events = []
        chat = self._chat(events)
        turn = type("Turn", (), {
            "reply": "Your system status is ready.",
            "source": "tool:system_status",
            "intent": {"tool": "system_status"},
            "needs_approval": False,
        })()
        with patch.object(service, "_run_offline_intent", return_value=turn), \
                patch.object(chat, "_settings_and_preferences") as settings:
            result = chat.send({"text": "system status", "local_only": True})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["provider"], "local-offline-tool")
        self.assertEqual(result["reply"], turn.reply)
        settings.assert_not_called()
        self.assertIn(("chat.provider", {"provider": "local-offline-tool",
                                         "model": "system_status"}), events)

    def test_manual_chat_executes_declared_tool_and_returns_real_result(self):
        events = []
        chat = self._chat(events)
        declaration = {"name": "open_app", "description": "Open an application",
                       "parameters": {"type": "OBJECT", "properties": {}}}
        executed = []
        chat.configure_tools(lambda: [declaration],
                             lambda name, args: executed.append((name, args)) or "Opened Notepad.")

        class ToolRouter:
            request = None
            def stream(self, request, _on_token, _stop_event, on_provider):
                self.request = request
                on_provider("ollama", "local")
                return ChatResult("", "ollama", "local", tool_calls=(
                    {"name": "open_app", "args": {"app_name": "Notepad"}},))

        router = ToolRouter()
        with patch.object(service, "_run_offline_intent", return_value=None), \
                patch.object(chat, "_settings_and_preferences",
                             return_value=(None, {"mode": "automatic"})), \
                patch.object(chat, "_router", return_value=router):
            result = chat.send({"text": "Open Notepad"})

        self.assertTrue(result["ok"], result)
        self.assertEqual(executed, [("open_app", {"app_name": "Notepad"})])
        self.assertEqual(result["reply"], "Opened Notepad.")
        self.assertIn("tools", router.request.needs)
        self.assertEqual(router.request.tools, (declaration,))

    def test_morning_briefing_request_loads_real_tools(self):
        chat = self._chat([])
        declaration = {"name": "weather_report", "description": "Live weather",
                       "parameters": {"type": "OBJECT", "properties": {}}}
        chat.configure_tools(lambda: [declaration], lambda *_: "Live weather unavailable.")

        class BriefingRouter:
            request = None
            def stream(self, request, _on_token, _stop_event, on_provider):
                self.request = request
                on_provider("ollama", "local")
                return ChatResult("Sources unavailable.", "ollama", "local")

        router = BriefingRouter()
        with patch.object(service, "_run_offline_intent", return_value=None), \
                patch.object(chat, "_settings_and_preferences",
                             return_value=(None, {"mode": "automatic"})), \
                patch.object(chat, "_router", return_value=router):
            result = chat.send({
                "text": "Generate a morning briefing using live weather and calendar sources; do not invent current information."
            })

        self.assertTrue(result["ok"], result)
        self.assertEqual(router.request.tools, (declaration,))

    def test_manual_chat_blocks_unavailable_model_tool_name(self):
        chat = self._chat([])
        chat.configure_tools(lambda: [{"name": "known_tool"}],
                             lambda *_args: self.fail("invalid tool must not run"))

        class ToolRouter:
            def stream(self, _request, _on_token, _stop_event, on_provider):
                on_provider("ollama", "local")
                return ChatResult("", "ollama", "local", tool_calls=(
                    {"name": "not_declared", "args": {}},))

        with patch.object(service, "_run_offline_intent", return_value=None), \
                patch.object(chat, "_settings_and_preferences",
                             return_value=(None, {"mode": "automatic"})), \
                patch.object(chat, "_router", return_value=ToolRouter()):
            result = chat.send({"text": "Launch something"})
        self.assertTrue(result["ok"], result)
        self.assertIn("blocked", result["reply"])

    def test_connectivity_recovery_does_not_cancel_an_active_local_reply(self):
        events = []
        chat = self._chat(events)
        started = threading.Event()
        release = threading.Event()
        observed_stop = []

        class BlockingRouter:
            def stream(self, _request, on_token, stop_event, on_provider):
                on_provider("ollama", "local")
                started.set()
                release.wait(2)
                observed_stop.append(stop_event.is_set())
                on_token("finished locally")
                return ChatResult("finished locally", "ollama", "local")

        result = []
        with patch.object(chat, "_settings_and_preferences",
                          return_value=(None, {"mode": "automatic"})), \
                patch.object(chat, "_router", return_value=BlockingRouter()), \
                patch.object(chat, "_provider_healthy", return_value=True):
            worker = threading.Thread(
                target=lambda: result.append(chat.send({"text": "hello"})))
            worker.start()
            self.assertTrue(started.wait(1))
            chat._on_connectivity_change(True)
            release.set()
            worker.join(2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(observed_stop, [False])
        self.assertTrue(result[0]["ok"], result)

    def test_connectivity_status_during_gemini_reply_cannot_override_response(self):
        events = []
        chat = self._chat(events)
        with chat._monitor._lock:
            chat._monitor._online = True
        started = threading.Event()
        release = threading.Event()

        class BlockingGeminiRouter:
            def stream(self, _request, on_token, stop_event, on_provider):
                on_provider("gemini", "gemini-test")
                started.set()
                release.wait(2)
                on_token("cloud answer")
                return ChatResult("cloud answer", "gemini", "gemini-test")

        result = []
        with patch.object(chat, "_settings_and_preferences",
                          return_value=(None, {"mode": "automatic"})), \
                patch.object(chat, "_router", return_value=BlockingGeminiRouter()), \
                patch.object(chat, "_provider_healthy", return_value=True):
            worker = threading.Thread(
                target=lambda: result.append(chat.send({"text": "hello"})))
            worker.start()
            self.assertTrue(started.wait(1))
            chat._on_connectivity_change(False)
            release.set()
            worker.join(2)

        self.assertFalse(worker.is_alive())
        self.assertTrue(result[0]["ok"], result)
        self.assertEqual(result[0]["provider"], "gemini")
        self.assertEqual(chat.provider_status, "ONLINE — GEMINI")


if __name__ == "__main__":
    unittest.main()
