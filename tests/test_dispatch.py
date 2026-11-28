"""Characterisation tests for tool dispatch.

WHY THIS FILE EXISTS
--------------------
main.py dispatches tools through several paths that grew independently:

    _execute_tool        (async)  safety + permissions + cache, then a big
                                  inline if/elif chain of ~50 tools
    _dispatch_action     (async)  another inline chain, falls back to _dispatch_action_sync
    _execute_tool_confirmed (async) runs a confirm-gated tool after the user pressed CONFIRM
    _dispatch_sync       (sync)   permission check, then _dispatch_action_sync
    _dispatch_action_sync (sync)  a SHORT chain of ~8 core actions

Adding one tool means editing several of these, and they can drift apart. These
tests pin down TODAY's behaviour so a consolidation can be done safely: if a
tool resolves through one path but not another, that is recorded here rather
than discovered by a user.

They are deliberately characterisation tests, not ideals - they assert what the
code does now, including the gaps. When dispatch is unified they should keep
passing; if a change makes one fail, that change altered real behaviour.

No live session, no network, no real tools: every action call is intercepted.
"""
from __future__ import annotations

import asyncio
import ast
import unittest
from pathlib import Path
from unittest import mock

_MAIN = Path(__file__).resolve().parent.parent / "main.py"
# The big `elif name == ...` chain used to live inside JarvisLive._execute_tool.
# It now lives in core/tools_dispatch.py as a free function taking the session as
# `host`, which is what brought main.py under the project's own HUGE_FILE_LINES
# self-check. The dispatch-shape assertions below therefore have to read THAT
# file: reading only main.py would find no handlers and fail with a misleading
# "declared but unreachable" message.
_DISPATCH = Path(__file__).resolve().parent.parent / "core" / "tools_dispatch.py"


def _function_source(src: str, func_name: str) -> str:
    """Return the source of a module-level function, by name."""
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.name == func_name:
            return ast.get_source_segment(src, node) or ""
    raise AssertionError(f"function {func_name!r} not found at module level")


def _method_source(src: str, method_name: str) -> str:
    """Return the source of a method of JarvisLive, by name.

    The tool chain moved to core/tools_dispatch.py, so a handful of names that
    used to be methods here are now free functions in that module. For those,
    main.py keeps only a one-line wrapper that delegates — and reading the
    wrapper tells you nothing about the guards, so the extracted implementation
    is preferred when it exists.
    """
    # Prefer the real implementation in the extracted dispatcher.
    dispatch_src = _DISPATCH.read_text(encoding="utf-8-sig")
    for candidate in (method_name.lstrip("_"), method_name):
        try:
            return _function_source(dispatch_src, candidate)
        except AssertionError:
            continue
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "JarvisLive":
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                        and child.name == method_name:
                    return ast.get_source_segment(src, child) or ""
    raise AssertionError(f"method {method_name!r} not found in JarvisLive")


class DispatchCoverageTests(unittest.TestCase):
    """Static shape of the dispatch chains.

    These do not run the tools - they read the source. That is enough to catch
    the failure mode that matters: a tool that is declared to the model but not
    reachable through a given dispatch path.
    """

    @classmethod
    def setUpClass(cls) -> None:
        # utf-8-sig, not utf-8: main.py is saved with a UTF-8 BOM, and reading it
        # as plain utf-8 leaves the BOM as a leading U+FEFF, which ast.parse
        # rejects as an invalid non-printable character. utf-8-sig strips it when
        # present and is identical to utf-8 when it is not, so this reads both
        # files correctly. (The same fix applies to any source-reading test here.)
        cls.src = _MAIN.read_text(encoding="utf-8-sig")

    def _handled(self, method_name: str) -> set:
        """Tool names compared with `name == \"...\"` inside a method."""
        src = _method_source(self.src, method_name)
        tree = ast.parse(src)
        found = set()
        for node in ast.walk(tree):
            # name == "x"  /  name in ("x", "y")
            if isinstance(node, ast.Compare) and len(node.ops) == 1:
                left = node.left
                if isinstance(left, ast.Name) and left.id == "name":
                    for comp in node.comparators:
                        if isinstance(comp, ast.Constant) and isinstance(comp.value, str):
                            found.add(comp.value)
                        elif isinstance(comp, (ast.Tuple, ast.List)):
                            for el in comp.elts:
                                if isinstance(el, ast.Constant) and isinstance(el.value, str):
                                    found.add(el.value)
        return found

    def test_declared_tools_are_reachable_somewhere(self) -> None:
        """Every tool declared to the model should be handled by SOME path.

        A declaration with no handler is the worst kind of bug: the model calls
        it, and nothing happens.
        """
        declared = set()
        # The declarations moved to core/tool_declarations.py; read that so the
        # set is still the real schema the model is given, not an empty one.
        decl_src = (Path(__file__).resolve().parent.parent
                    / "core" / "tool_declarations.py").read_text(encoding="utf-8-sig")
        tree = ast.parse(decl_src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if isinstance(k, ast.Constant) and k.value == "name" \
                            and isinstance(v, ast.Constant) and isinstance(v.value, str):
                        declared.add(v.value)

        handlers = set()
        for meth in ("_execute_tool", "_dispatch_action",
                     "_dispatch_action_sync", "_run_selfcheck"):
            try:
                handlers |= self._handled(meth)
            except AssertionError:
                continue
        # Plugin-declared and registry-routed names are handled generically.
        handlers |= {"calendar_manager", "pomodoro"}

        unreachable = sorted(declared - handlers)
        self.assertEqual(
            unreachable, [],
            "declared to the model but no dispatch path handles them: "
            f"{unreachable}",
        )

    def test_core_actions_are_in_the_sync_path(self) -> None:
        """The sync path is what macros and the local fallback use.

        These are the tools that must work with no async session available.
        """
        handled = self._handled("_dispatch_action_sync")
        for tool in ("open_app", "web_search", "system_status", "computer_settings"):
            self.assertIn(tool, handled, f"{tool} missing from _dispatch_action_sync")

    def test_new_tools_are_reachable_from_both_paths(self) -> None:
        """The three electronics tools were added to both paths on purpose.

        They are read-only and useful during a fallback, so a regression that
        drops them from the sync path is a real defect, not a style change.
        """
        sync_handled = self._handled("_dispatch_action_sync")
        for tool in ("identify_component", "draw_schematic", "python_check"):
            self.assertIn(tool, sync_handled, f"{tool} missing from the sync path")

    def test_opencode_is_opt_in_and_normal_coding_tools_are_the_default(self) -> None:
        from core.tool_declarations import TOOL_DECLARATIONS

        declarations = {
            item["name"]: item["description"]
            for item in TOOL_DECLARATIONS
        }
        self.assertIn("ONLY when", declarations["opencode_run"])
        self.assertIn("explicitly asks", declarations["opencode_run"])
        self.assertIn("normal coding tools", declarations["opencode_run"])
        self.assertIn("unless the user explicitly asks", declarations["code_helper"])
        self.assertIn("unless the user explicitly asks", declarations["dev_agent"])

    def test_sync_dispatch_applies_the_permission_gate(self) -> None:
        """A macro must not be able to bypass a deny/confirm profile."""
        src = _method_source(self.src, "_dispatch_sync")
        self.assertIn("profile_for", src)
        self.assertIn("deny", src)
        self.assertIn("confirm", src)

    def test_execute_tool_applies_the_mandatory_safety_check(self) -> None:
        """is_forbidden runs BEFORE permissions; that order is load-bearing."""
        src = _method_source(self.src, "_execute_tool")
        self.assertIn("is_forbidden", src)
        self.assertLess(
            src.index("is_forbidden"), src.index("profile_for"),
            "the hard safety check must run before the configurable gate",
        )


class DispatchRuntimeTests(unittest.TestCase):
    """Exercise _dispatch_action_sync for real, with the tools intercepted.

    This is the path macros use, and it runs on a worker thread with no asyncio,
    so it can be called directly in a test.
    """

    def _make_harness(self):
        """A JarvisLive instance with the UI and registry stubbed.

        Built via __new__ so no session, no Qt window and no API key are needed -
        we only want the dispatch methods.
        """
        import main as m

        obj = m.JarvisLive.__new__(m.JarvisLive)
        obj.ui = mock.MagicMock()
        obj.ui.muted = True
        obj._plugin_registry = mock.MagicMock()
        obj._plugin_registry.has.return_value = False
        return m, obj

    def test_sync_dispatch_routes_open_app(self) -> None:
        m, obj = self._make_harness()
        with mock.patch.object(m, "open_app", return_value="Opened Chrome.") as fn:
            out = obj._dispatch_action_sync("open_app", {"app_name": "Chrome"})
        self.assertEqual(out, "Opened Chrome.")
        fn.assert_called_once()
        # The convention: positional-free, keyword call with parameters/player.
        _, kwargs = fn.call_args
        self.assertEqual(kwargs.get("parameters"), {"app_name": "Chrome"})
        self.assertIs(kwargs.get("player"), obj.ui)

    def test_sync_dispatch_routes_identify_component(self) -> None:
        m, obj = self._make_harness()
        with mock.patch.object(m, "identify_component", return_value="It is an ESP32.") as fn:
            out = obj._dispatch_action_sync("identify_component", {})
        self.assertEqual(out, "It is an ESP32.")
        fn.assert_called_once()

    def test_sync_dispatch_unknown_tool_is_reported_not_raised(self) -> None:
        _, obj = self._make_harness()
        out = obj._dispatch_action_sync("definitely_not_a_tool", {})
        self.assertIsInstance(out, str)
        self.assertIn("not available", out)

    def test_sync_dispatch_tool_exception_becomes_a_string(self) -> None:
        """A crashing tool must not propagate into the caller."""
        m, obj = self._make_harness()
        with mock.patch.object(m, "open_app", side_effect=RuntimeError("boom")):
            out = obj._dispatch_action_sync("open_app", {"app_name": "X"})
        self.assertIsInstance(out, str)
        self.assertIn("failed", out.lower())

    def test_sync_dispatch_honours_a_deny_profile(self) -> None:
        """'deny' must stop the call before the tool runs."""
        m, obj = self._make_harness()
        with mock.patch("core.permissions.profile_for", return_value="deny"), \
             mock.patch.object(m, "open_app") as fn:
            out = obj._dispatch_sync("open_app", {"app_name": "Chrome"})
        fn.assert_not_called()
        self.assertIn("not permitted", out)

    def test_opencode_is_always_confirmation_gated(self) -> None:
        from core import permissions

        self.addCleanup(permissions.load_from_config, None)
        permissions.load_from_config({
            "tool_permissions": {"opencode_run": "auto"},
            "tool_permission_default": "auto",
        })
        self.assertEqual(permissions.profile_for("opencode_run"), "confirm")

    def test_live_opencode_dispatch_waits_for_confirmation(self) -> None:
        from types import SimpleNamespace

        from core import tools_dispatch

        host = mock.MagicMock()
        host.ui.muted = True
        response_type = lambda **kwargs: SimpleNamespace(**kwargs)
        with (
            mock.patch.object(
                tools_dispatch,
                "_genai_types",
                return_value=SimpleNamespace(FunctionResponse=response_type),
            ),
            mock.patch("core.mind.safety.is_forbidden", return_value=(False, "")),
            mock.patch("core.confirm.request", return_value="Waiting for approval.") as request,
            mock.patch("actions.opencode_bridge.opencode_run") as run,
        ):
            result = asyncio.run(tools_dispatch.execute_tool(
                host,
                SimpleNamespace(
                    name="opencode_run",
                    args={"prompt": "Change a file"},
                    id="opencode-confirm-test",
                ),
            ))

        run.assert_not_called()
        request.assert_called_once()
        self.assertEqual(result.response["result"], "Waiting for approval.")

    def test_confirmed_opencode_dispatch_runs_the_bridge(self) -> None:
        m, obj = self._make_harness()
        with mock.patch(
            "actions.opencode_bridge.opencode_run",
            return_value="OpenCode completed the task.",
        ) as run:
            result = asyncio.run(obj._dispatch_action(
                "opencode_run", {"prompt": "Change a file"},
            ))

        self.assertEqual(result, "OpenCode completed the task.")
        run.assert_called_once()

    def test_sync_dispatch_confirm_profile_does_not_run_the_tool(self) -> None:
        """'confirm' must ask, never execute.

        This is the rule that stops a macro from self-approving a gated action.
        """
        m, obj = self._make_harness()
        with mock.patch("core.permissions.profile_for", return_value="confirm"), \
             mock.patch.object(m, "open_app") as fn:
            out = obj._dispatch_sync("open_app", {"app_name": "Chrome"})
        fn.assert_not_called()
        self.assertIn("confirmation", out.lower())

    def test_sync_dispatch_fails_closed_when_permission_lookup_fails(self) -> None:
        m, obj = self._make_harness()
        with mock.patch(
            "core.permissions.profile_for", side_effect=OSError("config unavailable")
        ), mock.patch.object(m, "open_app") as fn:
            out = obj._dispatch_sync("open_app", {"app_name": "Chrome"})

        fn.assert_not_called()
        self.assertIn("permission", out.lower())
        self.assertIn("not run", out.lower())

    def test_live_dispatch_routes_selfcheck_tools_to_the_session_handler(self) -> None:
        from types import SimpleNamespace

        from core import tools_dispatch

        host = mock.MagicMock()
        host.ui.muted = True
        host._run_selfcheck.return_value = "Scanned 12 files."
        response_type = lambda **kwargs: SimpleNamespace(**kwargs)
        with (
            mock.patch.object(
                tools_dispatch,
                "_genai_types",
                return_value=SimpleNamespace(FunctionResponse=response_type),
            ),
            mock.patch("core.mind.safety.is_forbidden", return_value=(False, "")),
            mock.patch("core.permissions.profile_for", return_value="auto"),
            mock.patch("core.tool_cache.get", return_value=None),
            mock.patch("core.tool_cache.put"),
        ):
            result = asyncio.run(tools_dispatch.execute_tool(
                host,
                SimpleNamespace(
                    name="selfcheck_scan", args={}, id="selfcheck-test",
                ),
            ))

        host._run_selfcheck.assert_called_once_with("selfcheck_scan", {})
        self.assertEqual(
            result.response,
            {"result": "Scanned 12 files."},
        )

    def test_live_dispatch_fails_closed_when_permission_lookup_fails(self) -> None:
        from types import SimpleNamespace

        from core import tools_dispatch

        host = mock.MagicMock()
        host.ui.muted = True
        response_type = lambda **kwargs: SimpleNamespace(**kwargs)
        with (
            mock.patch.object(
                tools_dispatch,
                "_genai_types",
                return_value=SimpleNamespace(FunctionResponse=response_type),
            ),
            mock.patch("core.mind.safety.is_forbidden", return_value=(False, "")),
            mock.patch(
                "core.permissions.profile_for",
                side_effect=OSError("config unavailable"),
            ),
            mock.patch.object(host, "_dispatch_action_sync") as dispatch_action,
        ):
            result = asyncio.run(tools_dispatch.execute_tool(
                host,
                SimpleNamespace(
                    name="open_app",
                    args={"app_name": "Chrome"},
                    id="permission-error-test",
                ),
            ))

        dispatch_action.assert_not_called()
        self.assertIn("permission", result.response["result"].lower())
        self.assertIn("not run", result.response["result"].lower())
        host.ui.write_log.assert_called_once()

    def test_live_dispatch_routes_assistant_introduction(self) -> None:
        from types import SimpleNamespace

        from core import tools_dispatch

        host = mock.MagicMock()
        host.ui.muted = True
        response_type = lambda **kwargs: SimpleNamespace(**kwargs)
        with (
            mock.patch.object(
                tools_dispatch,
                "_genai_types",
                return_value=SimpleNamespace(FunctionResponse=response_type),
            ),
            mock.patch("core.mind.safety.is_forbidden", return_value=(False, "")),
            mock.patch("core.permissions.profile_for", return_value="auto"),
            mock.patch("core.tool_cache.get", return_value=None),
            mock.patch("core.tool_cache.put"),
            mock.patch(
                "actions.assistant_intro.introduce",
                return_value="Hello, Alex. I'm JARVIS.",
            ) as introduce,
        ):
            result = asyncio.run(tools_dispatch.execute_tool(
                host,
                SimpleNamespace(
                    name="assistant_intro",
                    args={"name": "Alex"},
                    id="intro-test",
                ),
            ))

        introduce.assert_called_once_with(parameters={"name": "Alex"}, player=host.ui)
        self.assertEqual(result.response, {"result": "Hello, Alex. I'm JARVIS."})


class SkillLayerTests(unittest.TestCase):
    """The SKILL.md layer, exercised against a throwaway directory.

    Skills are advisory text injected into the prompt, so the things that must
    hold are: a valid file parses, an invalid one is rejected instead of
    injected, the block respects its budget, and a skill can never be mistaken
    for a tool. These run against a temp dir so the real skills/ folder is
    untouched.
    """

    def setUp(self) -> None:
        import tempfile
        from core import skills as sk

        self.sk = sk
        self._real_dir = sk.SKILLS_DIR
        self._real_index = sk.INDEX_PATH
        self._tmp = tempfile.TemporaryDirectory()
        sk.SKILLS_DIR = Path(self._tmp.name)
        sk.INDEX_PATH = Path(self._tmp.name) / "_index.json"

    def tearDown(self) -> None:
        self.sk.SKILLS_DIR = self._real_dir
        self.sk.INDEX_PATH = self._real_index
        self._tmp.cleanup()

    def test_round_trip_write_discover_inject(self) -> None:
        msg = self.sk.write_skill(
            "deploy_site", "Ship a static site",
            "1. Build\n2. Copy dist\n3. Verify", ["deploy"],
        )
        self.assertIn("deploy_site", msg)
        found = self.sk.discover_skills()
        self.assertEqual([r["name"] for r in found], ["deploy_site"])
        self.assertTrue(found[0]["valid"])
        block = self.sk.format_skills_for_prompt()
        self.assertIn("deploy_site", block)
        self.assertIn("Copy dist", block)

    def test_no_skills_means_no_prompt_block(self) -> None:
        """An empty skills dir must contribute exactly nothing to the prompt."""
        self.assertEqual(self.sk.format_skills_for_prompt(), "")

    def test_unusable_names_are_rejected(self) -> None:
        for bad in ("", "   ", "!!!", "123", "@@@"):
            msg = self.sk.write_skill(bad, "d", "1. step")
            self.assertIn("could not", msg.lower(), f"{bad!r} should be refused")
        self.assertEqual(self.sk.discover_skills(), [])

    def test_empty_body_is_rejected(self) -> None:
        msg = self.sk.write_skill("empty_one", "d", "   \n\n  ")
        self.assertIn("enough detail", msg)
        self.assertEqual(self.sk.discover_skills(), [])

    def test_overwrite_is_refused_by_default(self) -> None:
        self.sk.write_skill("keep_me", "first", "1. original")
        msg = self.sk.write_skill("keep_me", "second", "1. replaced")
        self.assertIn("already exists", msg)
        # The original must survive an uninvited overwrite.
        self.assertIn("original", self.sk.format_skills_for_prompt())

    def test_overwrite_works_when_explicit(self) -> None:
        self.sk.write_skill("change_me", "first", "1. original")
        self.sk.write_skill("change_me", "second", "1. replaced", overwrite=True)
        block = self.sk.format_skills_for_prompt()
        self.assertIn("replaced", block)
        self.assertNotIn("original", block)

    def test_invalid_file_is_never_injected(self) -> None:
        (Path(self._tmp.name) / "broken.md").write_text("---\nname: bad name!!\n---\nsteps", encoding="utf-8")
        recs = self.sk.discover_skills()
        self.assertEqual(len(recs), 1)
        self.assertFalse(recs[0]["valid"])
        self.assertEqual(self.sk.format_skills_for_prompt(), "")

    def test_underscore_files_are_skipped(self) -> None:
        (Path(self._tmp.name) / "_index.json").write_text("{}", encoding="utf-8")
        (Path(self._tmp.name) / "_scratch.md").write_text("ignore me", encoding="utf-8")
        self.assertEqual(self.sk.discover_skills(), [])

    def test_budget_is_enforced(self) -> None:
        """A pile of oversized skills must not blow the prompt budget."""
        for i in range(40):
            self.sk.write_skill(f"skill_{i:02d}", "d", "- " + ("x" * 300))
        block = self.sk.format_skills_for_prompt()
        self.assertLessEqual(len(block), self.sk.SKILL_BUDGET_CHARS + 600)

    def test_header_states_skills_add_no_tools(self) -> None:
        """The injected block must tell the model these are not capabilities."""
        self.sk.write_skill("note_one", "d", "1. step")
        block = self.sk.format_skills_for_prompt()
        self.assertIn("no new tools", block.lower())

    def test_most_used_skill_ranks_first(self) -> None:
        self.sk.write_skill("alpha", "d", "1. a")
        self.sk.write_skill("beta", "d", "1. b")
        for _ in range(5):
            self.sk.note_skill_used("beta")
        rows = self.sk.list_for_ui()
        self.assertEqual(rows[0]["name"], "beta")
        self.assertEqual(rows[0]["uses"], 5)

    def test_forget_removes_file_and_entry(self) -> None:
        self.sk.write_skill("gone_soon", "d", "1. step")
        self.assertIn("Removed", self.sk.forget_skill("gone_soon"))
        self.assertEqual(self.sk.discover_skills(), [])
        self.assertEqual(self.sk.list_for_ui(), [])

    def test_record_skill_action_never_raises(self) -> None:
        """The tool must return a string for any input, including junk."""
        from actions.record_skill import run
        for params in ({}, {"name": None}, {"name": "x"},
                       {"name": "y", "instructions": None},
                       {"name": "z", "instructions": "1. ok", "triggers": ["a", "b"]}):
            self.assertIsInstance(run(params), str)


class SoulLayerTests(unittest.TestCase):
    """SOUL.md — the user's standing instructions.

    These read main.py rather than run it, because building a real
    LiveConnectConfig needs an API key and a network. The properties that matter
    are positional and are visible in the source.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.src = (_MAIN.read_text(encoding="utf-8-sig"))
        cls.soul = Path(__file__).resolve().parent.parent / "SOUL.md"

    def test_soul_file_ships(self) -> None:
        self.assertTrue(self.soul.exists(), "SOUL.md should ship with the project")
        self.assertGreater(len(self.soul.read_text(encoding="utf-8")), 200)

    def test_soul_is_read_at_connect_time(self) -> None:
        """Read on every _build_config, so edits apply without a restart."""
        self.assertIn('BASE_DIR / "SOUL.md"', self.src)

    def test_soul_is_optional(self) -> None:
        """A missing SOUL.md must be silent, not a crash."""
        src = self.src
        idx = src.index('BASE_DIR / "SOUL.md"')
        window = src[idx:idx + 400]
        self.assertIn("except Exception", window)

    def test_soul_sits_between_identity_and_memory(self) -> None:
        """Order is load-bearing: identity wins over soul, soul frames memory."""
        i_identity = self.src.index("parts = [time_ctx, identity_ctx]")
        i_soul = self.src.index('BASE_DIR / "SOUL.md"')
        i_mem = self.src.index("if mem_str:")
        i_skills = self.src.index("format_skills_for_prompt()")
        self.assertLess(i_identity, i_soul, "identity must precede SOUL.md")
        self.assertLess(i_soul, i_mem, "SOUL.md must precede the memory block")
        self.assertLess(i_mem, i_skills, "memory must precede learned procedures")

    def test_soul_adds_no_tools(self) -> None:
        """SOUL.md is prose. It must not be a back door for tool registration."""
        text = self.soul.read_text(encoding="utf-8")
        self.assertNotIn("run(", text)
        self.assertNotIn('"name":', text)

    def test_prompt_txt_routes_record_skill(self) -> None:
        """The routing block in core/prompt.txt must mention the new tool."""
        prompt = (_MAIN.parent / "core" / "prompt.txt").read_text(encoding="utf-8")
        self.assertIn("record_skill", prompt)


if __name__ == "__main__":
    unittest.main()
