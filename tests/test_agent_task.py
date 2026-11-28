import unittest
from types import SimpleNamespace
from unittest import mock

from core import tools_dispatch


class AgentPlanValidationTests(unittest.TestCase):
    def test_parses_ordered_json_arguments(self):
        goal, steps = tools_dispatch._validate_agent_plan(
            {
                "goal": "Check system and remember the result",
                "steps": [
                    {"tool": "system_status", "arguments": "{}"},
                    {
                        "tool": "save_memory",
                        "arguments": '{"category":"notes","key":"system_check","value":"done"}',
                    },
                ],
            },
            {"system_status", "save_memory"},
        )
        self.assertEqual(goal, "Check system and remember the result")
        self.assertEqual(steps[1]["arguments"]["key"], "system_check")

    def test_rejects_recursion_unknown_tools_bad_json_and_excess_steps(self):
        invalid_plans = [
            ({"goal": "loop", "steps": [{"tool": "agent_task", "arguments": "{}"}]},
             {"agent_task"}),
            ({"goal": "unknown", "steps": [{"tool": "missing", "arguments": "{}"}]},
             {"system_status"}),
            ({"goal": "bad json", "steps": [{"tool": "system_status", "arguments": "{"}]},
             {"system_status"}),
            ({"goal": "too long", "steps": [
                {"tool": "system_status", "arguments": "{}"} for _ in range(7)
            ]}, {"system_status"}),
        ]
        for args, tools in invalid_plans:
            with self.subTest(goal=args["goal"]), self.assertRaises(ValueError):
                tools_dispatch._validate_agent_plan(args, tools)


class AgentPlanExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_executes_steps_in_order(self):
        host = SimpleNamespace(
            ui=SimpleNamespace(write_log=mock.Mock()),
            _plugin_registry=None,
        )
        calls = []

        async def fake_execute(_host, fc):
            calls.append((fc.name, fc.args))
            return SimpleNamespace(response={"result": f"{fc.name} complete"})

        with mock.patch.object(tools_dispatch, "execute_tool", side_effect=fake_execute):
            result = await tools_dispatch._execute_agent_plan(
                host,
                {
                    "goal": "Inspect the system",
                    "steps": [
                        {"tool": "system_status", "arguments": "{}"},
                        {"tool": "system_status", "arguments": "{}"},
                    ],
                },
            )

        self.assertEqual([name for name, _ in calls], ["system_status", "system_status"])
        self.assertIn("Plan: Inspect the system", result)
        self.assertIn("2. system_status: system_status complete", result)

    async def test_background_step_pauses_remaining_steps(self):
        host = SimpleNamespace(
            ui=SimpleNamespace(write_log=mock.Mock()),
            _plugin_registry=None,
        )
        calls = []

        async def fake_execute(_host, fc):
            calls.append(fc.name)
            return SimpleNamespace(response={"result": "[BACKGROUND] scan started"})

        with mock.patch.object(tools_dispatch, "execute_tool", side_effect=fake_execute):
            result = await tools_dispatch._execute_agent_plan(
                host,
                {
                    "goal": "Scan, then report",
                    "steps": [
                        {"tool": "background_task", "arguments": "{}"},
                        {"tool": "system_status", "arguments": "{}"},
                    ],
                },
            )

        self.assertEqual(calls, ["background_task"])
        self.assertIn("1 remaining step(s) were not run", result)

    async def test_failed_step_pauses_remaining_steps(self):
        host = SimpleNamespace(
            ui=SimpleNamespace(write_log=mock.Mock()),
            _plugin_registry=None,
        )
        calls = []

        async def fake_execute(_host, fc):
            calls.append(fc.name)
            return SimpleNamespace(response={"result": "Tool 'system_status' failed: unavailable"})

        with mock.patch.object(tools_dispatch, "execute_tool", side_effect=fake_execute):
            result = await tools_dispatch._execute_agent_plan(
                host,
                {
                    "goal": "Inspect, then summarize",
                    "steps": [
                        {"tool": "system_status", "arguments": "{}"},
                        {"tool": "save_memory", "arguments": "{}"},
                    ],
                },
            )

        self.assertEqual(calls, ["system_status"])
        self.assertIn("1 remaining", result)


if __name__ == "__main__":
    unittest.main()
