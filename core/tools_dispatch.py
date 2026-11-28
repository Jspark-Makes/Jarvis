"""
core/tools_dispatch.py — the tool-execution half of the assistant.

WHY THIS FILE EXISTS
    main.py was 3828 lines, well over the project's own HUGE_FILE_LINES (2000)
    threshold, which its self-check reports as a critical size finding. The
    largest single block in it was _execute_tool: one method that grew to ~480
    lines because every capability the assistant gained added one more
    `elif name == ...` arm to it.

    Extracting it here is the highest-value split available in main.py, because
    the block is almost entirely self-contained: it reads args, calls an action
    or a small helper, and returns a types.FunctionResponse. The only things it
    needs from the live session are passed in through a small host object, so
    nothing here has to know about the event loop, the UI class or the audio
    pipeline.

HOW THE SPLIT AVOIDS AN IMPORT CYCLE
    main.py imports this module; this module must never import main.py. So the
    handful of things that genuinely live on the session — the UI, the plugin
    registry, the vision cooldown flags, the permission and session helpers —
    arrive through the `host` argument at call time, not through an import.

WHAT STAYED BEHIND
    The three permission/session helpers (_calls_auto_reply, _set_wallpaper,
    _python_eval, _games) are called with `self._...` in the original and are
    still reached the same way, through `host`. They are small and are used
    only from here, but moving them as well would have widened this change for
    no safety benefit — a second pass can lift them later.

This module deliberately does NOT define run_tool() for the confirm path; see
main.py's _execute_tool_confirmed, which stays there because it re-enters the
live session.
"""
from __future__ import annotations

import asyncio
import json
import traceback
import uuid
from pathlib import Path
from types import SimpleNamespace

from core import confirm as confirm_gate
from core import permissions as tool_permissions
from core import tool_cache
from core import macros as macro_store
from core import wake_word
from core import noise_gate
from core.mind.safety import is_forbidden
from core.exceptions import ConfigError
from actions.screen_processor import _capture_camera, _capture_screen


def _genai_types():
    """The google-genai `types` module, resolved lazily.

    main.py keeps the SDK import lazy so the app starts without it installed
    (see the _ensure_genai note there). Importing it at module scope here would
    undo that, because main.py imports this module on the launch path. Resolved
    per call instead — the import is cached by Python after the first time.
    """
    from google.genai import types
    return types


def _validate_agent_plan(args: dict, allowed_tools: set[str]) -> tuple[str, list[dict]]:
    """Validate a bounded plan before any of its steps can have side effects."""
    goal = str(args.get("goal", "")).strip()
    steps = args.get("steps")
    if not goal:
        raise ValueError("A plan needs a non-empty goal.")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 6:
        raise ValueError("A plan must contain between one and six steps.")

    validated = []
    for index, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise ValueError(f"Plan step {index} must be an object.")
        tool = str(step.get("tool", "")).strip()
        if not tool or tool == "agent_task" or tool not in allowed_tools:
            raise ValueError(f"Plan step {index} names an unavailable tool: {tool or '(empty)'}.")
        raw_arguments = step.get("arguments", "{}")
        if isinstance(raw_arguments, str):
            if len(raw_arguments) > 16_384:
                raise ValueError(f"Arguments for plan step {index} are too large.")
            try:
                arguments = json.loads(raw_arguments or "{}")
            except json.JSONDecodeError as exc:
                raise ValueError(f"Arguments for plan step {index} are not valid JSON: {exc.msg}.") from None
        else:
            arguments = raw_arguments
        if not isinstance(arguments, dict):
            raise ValueError(f"Arguments for plan step {index} must be a JSON object.")
        validated.append({"tool": tool, "arguments": arguments})
    return goal[:300], validated


async def _execute_agent_plan(host, args: dict, cancel_event=None) -> str:
    """Execute an ordered plan through normal tool dispatch and its safety gates."""
    from core.tool_declarations import TOOL_DECLARATIONS

    allowed_tools = {
        str(item.get("name"))
        for item in TOOL_DECLARATIONS
        if isinstance(item, dict) and item.get("name")
    }
    registry = getattr(host, "_plugin_registry", None)
    if registry is not None:
        allowed_tools.update(
            str(item.get("name"))
            for item in (registry.list_for_ui() or [])
            if isinstance(item, dict) and item.get("name")
        )

    goal, steps = _validate_agent_plan(args, allowed_tools)
    host.ui.write_log(f"PLAN: {goal} · {len(steps)} step(s)")
    results = []
    for index, step in enumerate(steps, 1):
        if cancel_event is not None and cancel_event.is_set():
            results.append(
                f"Plan cancelled before step {index}; {len(steps) - index + 1} step(s) remain."
            )
            break
        tool = step["tool"]
        host.ui.write_log(f"PLAN: step {index}/{len(steps)} · {tool}")
        response = await execute_tool(
            host,
            SimpleNamespace(name=tool, args=step["arguments"], id=uuid.uuid4().hex),
        )
        result = getattr(response, "response", {}).get("result", "")
        result_text = str(result or "No result returned.")
        results.append(f"{index}. {tool}: {result_text}")

        lowered_result = result_text.lower()
        is_failure = result_text.startswith(("Unknown tool:", "Failed", "Error")) or any(
            marker in lowered_result
            for marker in (
                " failed", "error:", "not permitted", "permission denied",
                "forbidden by safety", "cancelled", "canceled", "was denied",
                "nothing was done",
            )
        )
        if is_failure:
            results.append(f"Plan paused; later steps were not run. {len(steps) - index} remaining.")
            break
        if tool == "background_task" or "[BACKGROUND]" in result_text:
            results.append(
                f"Plan paused while this background job runs; "
                f"{len(steps) - index} remaining step(s) were not run."
            )
            break
    return f"Plan: {goal}\n" + "\n".join(results)


def _estimated_tool_seconds(name: str, args: dict) -> int:
    if name == "agent_task":
        estimates = {
            "disk_map": 120, "net_radar": 60, "web_search": 60,
            "image_creator": 120, "video_creator": 45, "file_processor": 90,
            "dev_agent": 300, "code_helper": 180, "flight_finder": 60,
        }
        return max(
            30,
            sum(estimates.get(str(step.get("tool")), 30)
                for step in (args.get("steps") or []) if isinstance(step, dict)),
        )
    return {
        "disk_map": 120,
        "net_radar": 60,
        "web_search": 60,
        "file_processor": 90,
        "image_creator": 120,
        "video_creator": 45,
        "dev_agent": 300,
        "code_helper": 180,
        "flight_finder": 60,
    }.get(name, 60)


def _image_reference_for_request(args: dict, player) -> str | None:
    """Use an attached image only when the request asks to edit or reference it."""
    explicit_reference = str(args.get("reference_image") or "").strip()
    if explicit_reference:
        return explicit_reference

    current_file = str(getattr(player, "current_file", None) or "").strip()
    if not current_file:
        return None
    if Path(current_file).suffix.lower() not in {
        ".jpg", ".jpeg", ".png", ".webp",
    }:
        return None

    prompt = str(args.get("prompt") or "").casefold()
    reference_cues = (
        "attached image", "attached photo", "attached picture",
        "uploaded image", "uploaded photo", "uploaded picture",
        "this image", "this photo", "this picture", "based on this",
        "edit this", "edit the image", "modify this", "modify the image",
        "reimagine this", "transform this image", "turn this into",
    )
    return current_file if any(cue in prompt for cue in reference_cues) else None


def _run_background_action(host, name: str, args: dict, cancel_event) -> str:
    """Dispatch selected long-running tools from a task worker, not the turn."""
    if name == "agent_task":
        return asyncio.run(_execute_agent_plan(host, args, cancel_event))
    if name in {"disk_map", "net_radar", "web_search"}:
        return str(host._dispatch_action_sync(name, args))
    if name == "open_app":
        from actions.open_app import open_app
        return str(open_app(parameters=args, response=None, player=host.ui) or "Application opened.")
    if name == "youtube_video":
        from actions.youtube_video import youtube_video
        return str(youtube_video(parameters=args, response=None, player=host.ui))
    if name == "file_processor":
        from actions.file_processor import file_processor
        params = dict(args)
        if not params.get("file_path") and getattr(host.ui, "current_file", None):
            params["file_path"] = host.ui.current_file
        return str(file_processor(parameters=params, player=host.ui))
    if name == "image_creator":
        from actions.image_creator import create_image
        params = dict(args)
        reference = _image_reference_for_request(params, host.ui)
        if reference:
            params["reference_image"] = reference
        return str(create_image(parameters=params, player=host.ui))
    if name == "video_creator":
        from actions.video_creator import create_video
        return str(create_video(args))
    if name == "dev_agent":
        from actions.dev_agent import dev_agent
        return str(dev_agent(parameters=args, player=host.ui))
    if name == "code_helper":
        from actions.code_helper import code_helper
        return str(code_helper(parameters=args, player=host.ui))
    if name == "flight_finder":
        from actions.flight_finder import flight_finder
        return str(flight_finder(parameters=args, player=host.ui))
    raise ValueError(f"Automatic background execution is not available for {name}.")


def _start_background_tool(host, name: str, args: dict) -> str:
    from core import tasks as task_runner

    label = str(args.get("goal") or name.replace("_", " ").title()).strip()[:160]
    estimate = _estimated_tool_seconds(name, args)
    task_id = task_runner.run_task(
        label,
        lambda cancel: _run_background_action(host, name, dict(args), cancel),
        summary=label,
        estimated_seconds=estimate,
    )
    if not task_id:
        return ""
    try:
        payload = json.dumps(task_runner.list_tasks(), ensure_ascii=False)
        host.ui.eval_js(f"window.pySetBackgroundTasks({payload});")
    except Exception as exc:
        print(f"[Tasks] Could not update task board: {exc}")
    return (
        f"[BACKGROUND] Started '{label}' (task {task_id}); estimated "
        f"{task_runner.format_duration(estimate)}. Continue responding and "
        "tell the user the task will notify them when complete."
    )


async def execute_tool(host, fc):
    """Run one tool call and return a types.FunctionResponse.

    `host` is the live JarvisLive instance. It is used for the UI, the plugin
    registry, the vision state and the four session-scoped helpers; everything
    else is a plain import.
    """
    types = _genai_types()
    name = fc.name
    args = dict(fc.args or {})

    log_args = "<redacted>" if name == "opencode_run" else args
    print(f"[JARVIS] 🔧 {name}  {log_args}")
    host.ui.set_state("THINKING")

    # Hard safety check runs before configurable permissions.
    forbidden, why = is_forbidden({"tool": name, "params": args})
    if forbidden:
        host.ui.write_log(f"SYS: Blocked by safety rule — {why}")
        return types.FunctionResponse(id=fc.id, name=name, response={"result": why})

    #13 — per-tool permission profile. Checked before anything runs. A
    # 'deny' tool never starts; a 'confirm' tool is routed through the same
    # UI-issued gate the shutdown commands use, so the model still cannot
    # self-approve. Unlisted tools default to 'auto' (unchanged behaviour).
    try:
        profile = tool_permissions.profile_for(name)
        if profile == "deny":
            host.ui.write_log(f"SYS: '{name}' is not permitted on this machine.")
            if not host.ui.muted:
                host.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": f"'{name}' is not permitted on this device."}
            )
        if profile == "confirm" and name not in tool_permissions.INTERNAL_CONFIRM_TOOLS:
            # Only tools NOT already self-gating (shutdown/wifi) come here.
            def _run_confirmed():
                # FIX: confirm.py runs callbacks in a worker, so bridge the async action back to the live loop.
                if host._loop is None or not host._loop.is_running():
                    return "The assistant session is not running; nothing was done."
                future = asyncio.run_coroutine_threadsafe(
                    host._execute_tool_confirmed(fc), host._loop
                )
                return future.result()

            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": confirm_gate.request(
                    key=name,
                    title=f"Allow: {name}?",
                    detail=f"The assistant wants to run '{name}' with {args}.",
                    run=_run_confirmed,
                )}
            )
    except Exception as _perm_err:
        message = (
            f"Could not verify the permission for '{name}'; the action was not run."
        )
        print(f"[Permissions] check failed for {name}: {_perm_err}")
        host.ui.write_log(f"SYS: {message}")
        if not host.ui.muted:
            host.ui.set_state("LISTENING")
        return types.FunctionResponse(
            id=fc.id,
            name=name,
            response={"result": message},
        )

    #18 — structured tool-result cache. Only read-only tools are cached
    # (see core/tool_cache.py); anything with a side effect is never in the
    # table, so this can only ever serve a fresh answer to a repeat question.
    try:
        cached = tool_cache.get(name, args)
        if cached is not None:
            print(f"[Cache] ⚡ {name} hit")
            if not host.ui.muted:
                host.ui.set_state("LISTENING")
            return types.FunctionResponse(id=fc.id, name=name,
                                          response={"result": cached})
    except Exception:
        pass
    if name == "save_memory":
        category = args.get("category", "notes")
        key      = args.get("key", "")
        value    = args.get("value", "")
        if key and value:
            from memory.memory_manager import update_memory
            update_memory({category: {key: {"value": value}}})
            print(f"[Memory] 💾 save_memory: {category}/{key} = {value}")
        if not host.ui.muted:
            host.ui.set_state("LISTENING")
        return types.FunctionResponse(
            id=fc.id, name=name,
            response={"result": "ok", "silent": True}
        )

    # Long-running operations and multi-tool plans do not hold the conversation
    # open. Safety and permission gates above still run before dispatch.
    _AUTO_BG = {
        "disk_map": {"scan", "largest", "types", "summary", "find"},
        "net_radar": {"hosts", "scan", "unknown", "connections"},
    }
    _bg_actions = _AUTO_BG.get(name)
    _AUTO_BG_TOOLS = {
        "agent_task", "web_search", "file_processor", "image_creator",
        "video_creator", "dev_agent", "code_helper", "flight_finder", "open_app",
        "youtube_video",
        # A Computer Use run is a multi-step plan whose writes wait on a human
        # approval per step; holding the conversation open for all of that is
        # the wrong shape. It reports through the HUD as it progresses.
        "computer_use",
    }
    # Add read-only or compute-heavy tools here as background workers become
    # supported. Side-effectful controls (messaging, file writes, power, etc.)
    # intentionally remain in the foreground for predictable confirmation.
    _AUTO_BG_ALL_ACTIONS = {"disk_map", "net_radar"}
    if (
        name in _AUTO_BG_TOOLS
        or name in _AUTO_BG_ALL_ACTIONS
        or (_bg_actions and str(args.get("action") or "").strip().lower() in _bg_actions)
    ):
        try:
            background_result = _start_background_tool(host, name, args)
        except Exception as exc:
            print(f"[Tasks] Could not start {name} in background: {exc}")
            background_result = ""
        if background_result:
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": background_result}
            )
        return types.FunctionResponse(
            id=fc.id,
            name=name,
            response={"result": (
                "I could not start the background task because the task queue is "
                "full or the worker could not be created. Nothing was run."
            )},
        )

    loop   = asyncio.get_event_loop()
    result = "Done."

    try:
        if name == "assistant_intro":
            from actions.assistant_intro import introduce
            result = introduce(parameters=args, player=host.ui)

        elif name.startswith("selfcheck_"):
            result = await loop.run_in_executor(
                None, lambda: host._run_selfcheck(name, args)
            )

        elif name == "agent_task":
            result = await _execute_agent_plan(host, args)

        elif name == "player_fullscreen":
            host.ui.player_fullscreen()
            result = "Toggled video fullscreen."

        elif name == "player_pause":
            host.ui.player_pause()
            result = "Toggled video playback."

        elif name == "player_next_server":
            host.ui.player_next_server()
            result = "Switched to the next video server."

        elif name == "recall_memory":
            # Local file search: no network, no second model. Kept out of
            # the executor deliberately — it is a dictionary scan over a few
            # hundred short strings, and a thread hop would cost more than
            # the work itself.
            from memory.memory_manager import search_memory
            result = search_memory(args.get("query", ""), limit=8)

        elif name == "undo":
            from core import undo as undo_stack
            if str(args.get("action", "")).lower().strip() == "list":
                items = undo_stack.history()
                result = ("Things I can undo, most recent first:\n"
                          + "\n".join(f"{i+1}. {t}" for i, t in enumerate(items))
                          ) if items else "I have not changed anything I can undo yet."
            else:
                result = await loop.run_in_executor(None, undo_stack.undo_last)

        elif name == "open_app":
            from actions.open_app import open_app
            r = await loop.run_in_executor(None, lambda: open_app(parameters=args, response=None, player=host.ui))
            result = r or f"Opened {args.get('app_name')}."

        elif name == "background_task":
            from actions.tasks import run as tasks_run
            r = await loop.run_in_executor(None, lambda: tasks_run(args, player=host.ui))
            result = r or "Task action failed."

        elif name == "net_radar":
            from actions.net_radar import run as net_radar_run
            r = await loop.run_in_executor(None, lambda: net_radar_run(args, player=host.ui))
            result = r or "Done."

        elif name == "disk_map":
            from actions.disk_map import run as disk_map_run
            r = await loop.run_in_executor(None, lambda: disk_map_run(args, player=host.ui))
            result = r or "Done."

        elif name == "open_panel":
            # The floating companion is a native window, not a WebEngine panel.
            view = str(args.get("view") or "").strip().lower()
            if view in {"gesture", "gestures", "hand gesture", "hand gestures", "gesture mode"}:
                island = getattr(host.ui, "_floating", None)
                if island is None:
                    result = "The hand-gesture panel is unavailable in this session."
                else:
                    island.open_panel("gestures")
                    result = "Opened hand gestures. Use its button to enable the camera; consent is required."
            elif view in {"floating", "float", "floating ui", "floating console", "companion", "mini jarvis", "mini window", "floating window"}:
                if getattr(host.ui, "_floating", None) is None:
                    result = "The floating JARVIS companion is unavailable in this session."
                else:
                    host.ui.open_floating()
                    result = "Opened the floating JARVIS companion."
            else:
                # Bring a HUD panel forward: "open system status" -> monitor view.
                # The mapping lives in the UI (activateView) so the HUD stays the
                # single source of truth for what a panel is called.
                ALIASES = {
                    "system status": "monitor", "status": "monitor", "monitor": "monitor",
                    "earthquake": "quakes", "earthquakes": "quakes",
                    "globe": "quakes", "the globe": "quakes", "3d earth": "quakes",
                    "earth": "quakes", "world": "quakes", "satellite": "quakes",
                    "weather": "weather", "forecast": "weather", "climate": "weather",
                    "disk map": "diskmap", "disk": "diskmap", "storage": "diskmap",
                    "network": "netradar", "network radar": "netradar", "wifi": "netradar", "lan": "netradar",
                }
                view = ALIASES.get(view, view)
                try:
                    host.ui.show_panel(view)
                    result = f"Opened the {view} panel."
                except Exception as e:
                    result = f"Could not open the {view} panel: {e}"

        elif name == "weather_report":
            from actions.weather_report import weather_action
            r = await loop.run_in_executor(None, lambda: weather_action(parameters=args, player=host.ui))
            result = r or "Weather delivered."

        elif name == "browser_control":
            from actions.browser_control import browser_control
            r = await loop.run_in_executor(None, lambda: browser_control(parameters=args, player=host.ui))
            result = r or "Done."

        elif name == "file_controller":
            from actions.file_controller import file_controller
            r = await loop.run_in_executor(None, lambda: file_controller(parameters=args, player=host.ui))
            result = r or "Done."

        elif name == "send_message":
            from actions.send_message import send_message
            r = await loop.run_in_executor(None, lambda: send_message(parameters=args, response=None, player=host.ui, session_memory=None))
            result = r or f"Message sent to {args.get('receiver')}."

        elif name == "calls_auto_reply":
            r = await loop.run_in_executor(None, lambda: host._calls_auto_reply(args))
            result = r or "Done."

        elif name == "set_wallpaper":
            r = await loop.run_in_executor(None, lambda: host._set_wallpaper(args))
            result = r or "Done."

        elif name == "games":
            r = await loop.run_in_executor(None, lambda: host._games(args))
            result = r or "Done."

        elif name == "python_eval":
            # The sandbox is CPU-bound and may sit for its whole timeout, so
            # it never runs on the event loop thread.
            r = await loop.run_in_executor(None, lambda: host._python_eval(args))
            result = r or "Done."

        elif name == "reminder":
            from actions.reminder import reminder
            r = await loop.run_in_executor(None, lambda: reminder(parameters=args, response=None, player=host.ui))
            result = r or "Reminder set."

        elif name == "youtube_video":
            from actions.youtube_video import youtube_video
            r = await loop.run_in_executor(None, lambda: youtube_video(parameters=args, response=None, player=host.ui))
            result = r or "Done."

        elif name == "screen_process":
            import time as _t_mod
            _now = _t_mod.monotonic()
            _cooldown = 4.0  # seconds — covers echo window after speaking ends
            if host._vision_busy or (_now - host._vision_last_time) < _cooldown:
                _wait = max(0, _cooldown - (_now - host._vision_last_time))
                print(f"[Vision] ⏳ Cooldown active ({_wait:.1f}s remaining) — ignoring duplicate call")
                result = "Vision is still processing the previous request. I will not call this again."
            else:
                host._vision_busy      = True
                host._vision_last_time = _now
                angle     = args.get("angle", "screen").lower()
                user_text = args.get("text", "What do you see?")
                if angle == "camera":
                    img_b, mime_t = await loop.run_in_executor(None, _capture_camera)
                    host.ui.start_camera_stream()
                    # Push the captured frame into the HUD camera panel.
                    # start_camera_stream() only makes the panel VISIBLE
                    # (pySetCameraStream adds .active); it sets no image, so
                    # without this call cameraImg keeps its empty src and the
                    # user sees a black panel while JARVIS answers about a
                    # photo they cannot see. Every other vision path
                    # (identify_component, screen_processor, calorie_counter)
                    # already calls show_camera_frame — this one did not.
                    try:
                        host.ui.show_camera_frame(img_b)
                    except Exception as _e:
                        print(f"[Vision] ⚠️  Could not push frame to HUD: {_e}")
                    host._vision_cam_active = True
                    host._vision_hold_is_screen = False
                    print(f"[Vision] 📷 Camera: {len(img_b):,} bytes")
                    _stall = "camera"
                else:
                    img_b, mime_t = await loop.run_in_executor(None, _capture_screen)
                    # Show the screenshot too, in the same panel — otherwise
                    # "look at my screen" answers about an image the user
                    # never gets to see.
                    try:
                        host.ui.show_camera_frame(img_b)
                    except Exception as _e:
                        print(f"[Vision] ⚠️  Could not push screen to HUD: {_e}")
                    host._vision_hold_is_screen = True
                    print(f"[Vision] 🖥️  Screen: {len(img_b):,} bytes")
                    _stall = "screen"
                host._pending_vision = (img_b, mime_t, user_text, angle)
                result = (
                    f"[VISION_ACTIVE] {_stall.capitalize()} captured. "
                    f"Immediately say ONE short natural sentence in the user's own language, "
                    f"telling them you are looking at their {_stall} right now. "
                    f"Do NOT describe or guess content — the actual image arrives in the NEXT message."
                )

        elif name == "close_camera":
            host.ui.stop_camera_stream()
            result = "Camera closed."

        elif name == "identify_component":
            from actions.identify_component import identify_component
            r = await loop.run_in_executor(
                None,
                lambda: identify_component(
                    parameters=args, response=None,
                    player=host.ui, session_memory=None,
                ),
            )
            result = r or "I could not identify the component."

        elif name == "draw_schematic":
            from actions.draw_schematic import draw_schematic
            r = await loop.run_in_executor(
                None,
                lambda: draw_schematic(parameters=args, response=None, player=host.ui),
            )
            result = r or "Done."

        elif name == "record_skill":
            from actions.record_skill import record_skill_run
            r = await loop.run_in_executor(
                None,
                lambda: record_skill_run(
                    parameters=args, player=host.ui, session_memory=None,
                ),
            )
            result = r or "Done."

        elif name == "python_check":
            from actions.check_py import check_py
            r = await loop.run_in_executor(
                None,
                lambda: check_py(parameters=args, response=None, player=host.ui),
            )
            result = r or "Done."

        elif name == "computer_settings":
            from actions.computer_settings import computer_settings
            r = await loop.run_in_executor(None, lambda: computer_settings(parameters=args, response=None, player=host.ui))
            result = r or "Done."

        elif name == "desktop_control":
            from actions.desktop import desktop_control
            r = await loop.run_in_executor(None, lambda: desktop_control(parameters=args, player=host.ui))
            result = r or "Done."

        elif name == "code_helper":
            from actions.code_helper import code_helper
            r = await loop.run_in_executor(None, lambda: code_helper(parameters=args, player=host.ui, speak=host.speak))
            result = r or "Done."

        elif name == "dev_agent":
            from actions.dev_agent import dev_agent
            r = await loop.run_in_executor(None, lambda: dev_agent(parameters=args, player=host.ui, speak=host.speak))
            result = r or "Done."

        elif name == "opencode_run":
            from actions.opencode_bridge import opencode_run
            r = await loop.run_in_executor(
                None,
                lambda: opencode_run(parameters=args, player=host.ui),
            )
            result = r or "OpenCode returned no result."

        elif name == "web_search":
            from actions.web_search import web_search as web_search_action
            r = await loop.run_in_executor(None, lambda: web_search_action(parameters=args, player=host.ui))
            result = r or "Done."
            # Mirror results to the on-screen content panel
            _mode = args.get("mode", "search")
            if r and not r.startswith("No results") and not r.startswith("Search failed"):
                _query = args.get("query") or ", ".join(args.get("items", []))
                _label = f"{_mode.upper()} — {_query[:38]}" if _query else _mode.upper()
                host.ui.show_content(_label, r)
        elif name == "computer_use":
            # Long-running by nature: a plan is several steps, each of which may
            # wait on a human approval. It runs on the executor thread like any
            # other blocking action; its own per-step gate (core/confirm.py) is
            # what protects the machine, not the tool dispatcher.
            from core.features.computer_use import tools as computer_use_tools
            r = await loop.run_in_executor(
                None, lambda: computer_use_tools.run(args, player=host.ui))
            result = r or "Done."

        elif name == "desktop_use":
            from core.features.computer_use.desktop import run as desktop_run
            r = await loop.run_in_executor(
                None, lambda: desktop_run(
                    str(args.get("task") or ""), window_title=str(args.get("window") or "")))
            result = (r.get("message") if r.get("ok") else r.get("error")) or "Desktop task stopped safely."

        elif name == "studying":
            # Studying Mode. Ingestion and the tutor briefs are file/CPU work,
            # so they run in the executor like every other blocking action. The
            # result is a BRIEF (excerpt + register + citation + check-in
            # question) that the model expands into speech; the HUD was fed
            # directly by the tool through player.study_push().
            from core.features.studying import tools as study_tools
            r = await loop.run_in_executor(
                None, lambda: study_tools.run(args, player=host.ui))
            result = r or "Done."

        elif name == "file_processor":
            from actions.file_processor import file_processor
            if not args.get("file_path") and host.ui.current_file:
                args["file_path"] = host.ui.current_file
            r = await loop.run_in_executor(
                None,
                lambda: file_processor(parameters=args, player=host.ui, speak=host.speak)
            )
            result = r or "Done."

        elif name == "image_creator":
            from actions.image_creator import create_image
            reference = _image_reference_for_request(args, host.ui)
            if reference:
                args["reference_image"] = reference
            result = await loop.run_in_executor(
                None, lambda: create_image(parameters=args, player=host.ui)
            )

        elif name == "video_creator":
            from actions.video_creator import create_video
            result = await loop.run_in_executor(None, lambda: create_video(args))

        elif name == "computer_control":
            from actions.computer_control import computer_control
            r = await loop.run_in_executor(None, lambda: computer_control(parameters=args, player=host.ui))
            result = r or "Done."

        elif name == "game_updater":
            from actions.game_updater import game_updater
            r = await loop.run_in_executor(None, lambda: game_updater(parameters=args, player=host.ui, speak=host.speak))
            result = r or "Done."

        elif name == "flight_finder":
            from actions.flight_finder import flight_finder
            r = await loop.run_in_executor(None, lambda: flight_finder(parameters=args, player=host.ui))
            result = r or "Done."

        elif name == "show_flight_route":
            # Draws the route on the HUD globe (and switches the HUD to that
            # view). Off the event loop like every other HUD/IO action.
            from actions.show_flight_route import show_flight_route
            r = await loop.run_in_executor(
                None, lambda: show_flight_route(parameters=args, player=host.ui))
            result = r or "Done."

        elif name == "globe_manager":
            from actions.globe_manager import globe_manager
            r = await loop.run_in_executor(
                None, lambda: globe_manager(parameters=args, player=host.ui))
            result = r or "Done."

        elif name == "system_status":
            from actions.system_monitor import get_system_status
            r = await loop.run_in_executor(None, get_system_status)
            result = str(r)

        elif name == "manage_monitor":
            from actions.background_monitor import (
                add_monitor, remove_monitor, list_monitors,
            )
            action = args.get("action", "").lower().strip()
            topic  = args.get("topic", "").strip()
            if action == "add" and topic:
                result = await asyncio.to_thread(add_monitor, topic)
            elif action == "remove" and topic:
                result = await asyncio.to_thread(remove_monitor, topic)
            elif action == "list":
                topics = await asyncio.to_thread(list_monitors)
                result = ("Monitoring: " + ", ".join(topics)) if topics else "No topics are being monitored."
            else:
                result = "Specify action (add/remove/list) and a topic."

        elif name == "shutdown_jarvis":
            host._request_goodbye(tool_reply_pending=True)
            result = "Goodbye. JARVIS is closing."

        elif name == "run_macro":
            #20 — one tool call fans out to many, locally.
            action = str(args.get("action", "run")).lower().strip()
            if action == "list":
                names = macro_store.names()
                result = ("Available macros: " + ", ".join(names)) if names \
                    else "No macros are defined yet."
            elif action == "save":
                mname = str(args.get("name", "")).strip()
                raw = str(args.get("steps", ""))
                steps = []
                for line in raw.splitlines():
                    line = line.strip()
                    if not line or "|" not in line:
                        continue
                    tool_part, _, arg_part = line.partition("|")
                    sargs = {}
                    for pair in arg_part.split(","):
                        if "=" in pair:
                            k, _, v = pair.partition("=")
                            sargs[k.strip()] = v.strip()
                    steps.append({"tool": tool_part.strip(), "args": sargs})
                result = await asyncio.to_thread(macro_store.save, mname, steps)
            else:
                mname = str(args.get("name", "")).strip()
                result = await loop.run_in_executor(
                    None,
                    lambda: macro_store.run(
                        mname,
                        lambda t, a: host._dispatch_sync(t, a),
                        progress_cb=host.ui.show_content,
                    ),
                )

        elif name == "replay_session":
            #14 — read-only: re-render a past session in the content panel.
            result = host._replay_session(
                str(args.get("session_id", "") or ""),
                args.get("from_turn") or 1,
            )

        elif name == "permissions":
            #13 — inspect / change the permission table.
            action = str(args.get("action", "list")).lower().strip()
            if action == "set":
                result = host._set_permission(
                    str(args.get("tool", "")), str(args.get("profile", "")))
            else:
                result = host._list_permissions()

        elif name == "wake_word":
            #17 — toggle the local wake-word gate.
            action = str(args.get("action", "status")).lower().strip()
            if action == "enable":
                phrase = "neo"
                wake_word.configure(True, phrase)
                host._persist_wake_word(True, phrase)
                result = (f"Wake word on — I'll ignore the microphone until you say "
                          f"'{wake_word.status()['phrase']}'. Nothing is sent until then.")
            elif action == "disable":
                wake_word.configure(True, "neo")
                host._persist_wake_word(True, "neo")
                result = "Neo keeps the microphone gated until you say 'Neo'."
            else:
                st = wake_word.status()
                result = (f"Wake word is {'ON' if st['enabled'] else 'OFF'} "
                          f"(phrase '{st['phrase']}', detector: {st['backend']}).")

        elif name == "noise_control":
            # Background-noise suppression + always-listening control.
            action = str(args.get("action", "status")).lower().strip()
            if action == "enable":
                noise_gate.configure(enabled=True)
                try:
                    from memory.config_manager import save_noise_gate_enabled
                    save_noise_gate_enabled(True)
                except Exception:
                    pass
                result = ("Background-noise filtering is ON. I'll ignore fans, "
                          "traffic and room chatter, and only send your speech.")
            elif action == "disable":
                noise_gate.configure(enabled=False)
                try:
                    from memory.config_manager import save_noise_gate_enabled
                    save_noise_gate_enabled(False)
                except Exception:
                    pass
                result = "Background-noise filtering is OFF — I'm taking the raw microphone."
            elif action == "set_level":
                lvl = args.get("level", 0.5)
                noise_gate.configure(aggressiveness=lvl)
                try:
                    from memory.config_manager import save_noise_gate_level
                    save_noise_gate_level(lvl)
                except Exception:
                    pass
                result = f"Noise filtering strength set to {float(lvl):.1f}."
            elif action == "always_on":
                noise_gate.reset()
                noise_gate.configure(enabled=True)
                wake_word.configure(False)
                try:
                    from memory.config_manager import (
                        save_noise_gate_enabled, save_always_listening,
                    )
                    save_noise_gate_enabled(True)
                    save_always_listening(True)
                except Exception:
                    pass
                result = ("Always-listening is ON with noise filtering — I hear "
                          "normal speech continuously and ignore background noise.")
            else:
                st = noise_gate.status()
                result = (
                    f"Noise filtering is {'ON' if st['enabled'] else 'OFF'}, "
                    f"strength {st['aggressiveness']:.1f}, "
                    f"noise floor {st['noise_floor']:.0f}, "
                    f"{st['forwarded']} frames sent / {st['dropped']} filtered."
                )

        elif name == "define_word":
            from actions.define_word import define_word
            r = await loop.run_in_executor(None, lambda: define_word(parameters=args, player=host.ui))
            result = r or "No definition found."

        elif name == "unit_convert":
            from actions.unit_convert import unit_convert
            result = unit_convert(parameters=args, player=host.ui)

        # NOTE: clipboard history is NOT a core tool — plugins/clipboard_history.py
        # already provides it (search/recall/clear, disk-backed, undo-integrated),
        # and it is strictly more capable than a simple session ring. The loader
        # rejects any core tool whose name collides with a plugin, so this stays
        # plugin-only.

        elif name == "focus_timer":
            from actions.focus_timer import focus_timer
            result = focus_timer(parameters=args, player=host.ui)

        elif name == "network_check":
            from actions.network_check import network_check
            r = await loop.run_in_executor(None, lambda: network_check(parameters=args, player=host.ui))
            result = r or "Network check failed."

        elif name == "battery_report":
            from actions.battery_report import battery_report
            result = battery_report(parameters=args, player=host.ui)

        else:
            if host._plugin_registry.has(name):
                r = await loop.run_in_executor(
                    None,
                    lambda: host._plugin_registry.run(name, args, player=host.ui, session_memory=None)
                )
                result = r or "Done."
            else:
                result = f"Unknown tool: {name}"

    except Exception as e:
        result = f"Tool '{name}' failed: {e}"
        traceback.print_exc()
        host.speak_error(name, e)

    #18 — store the result for read-only tools so a repeat within the TTL is
    # answered locally. put() itself refuses side-effecting tools and errors.
    try:
        tool_cache.put(name, args, result)
    except Exception:
        pass
    if not host.ui.muted:
        host.ui.set_state("LISTENING")

    print(f"[JARVIS] 📤 {name} → {str(result)[:80]}")
    return types.FunctionResponse(
        id=fc.id, name=name,
        response={"result": result}
    )
