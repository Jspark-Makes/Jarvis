"Regression tests for automatic background dispatch of long operations."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch
from core import tools_dispatch
class BackgroundDispatchTests(unittest.TestCase):
    def test_long_read_only_operations_are_started_off_turn(self):
        cases = (
            ("disk_map", {"action": "scan"}),
            ("net_radar", {"action": "hosts"}),
            ("web_search", {"query": "latest climate research"}),
            ("file_processor", {"file_path": "report.pdf"}),
            ("dev_agent", {"goal": "inspect project"}),
        )
        for name, args in cases:
            with self.subTest(name=name), patch(
                "core.tools_dispatch._start_background_tool",
                return_value=f"[BACKGROUND] Started {name}",
            ) as start:
                host = SimpleNamespace(ui=SimpleNamespace(set_state=lambda _state: None, muted=False))
                fc = SimpleNamespace(name=name, args=args, id="test-id")
                result = tools_dispatch.asyncio.run(tools_dispatch.execute_tool(host, fc))
                start.assert_called_once_with(host, name, args)
                self.assertIn("[BACKGROUND]", result.response["result"])

    def test_sensitive_side_effect_tool_is_not_auto_backgrounded(self):
        host = SimpleNamespace(ui=SimpleNamespace(set_state=lambda _state: None, muted=False))
        fc = SimpleNamespace(name="send_message", args={"message": "hello"}, id="test-id")
        with patch("core.tools_dispatch._start_background_tool") as start:
            tools_dispatch.asyncio.run(tools_dispatch.execute_tool(host, fc))
        start.assert_not_called()

if __name__ == "__main__":
    unittest.main()
