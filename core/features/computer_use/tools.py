"""The `computer_use` tool — the model-facing surface of the local agent.

WHY THE DEFAULT IS A DRY RUN

    `action=run` with no `dry_run` builds the plan and executes it, but the
    expected path for a first request is plan-then-run: the model shows the plan,
    the user reads it, and only then does anything touch the disk. The brief's
    security gate lives in gate.py; this module is the switch that decides
    whether the gate is ever reached.

WHY THE TOOL NEVER GRANTS ITSELF PERMISSION

    There is no parameter anywhere in this module that widens what runs. The only
    path to "this command shape won't ask again" is the human pressing the third
    button in the confirmation, which flows from the UI into gate.request's
    on_always callback. An instruction like "always allow this" in the user's
    message reaches the model, not this code, so the model cannot turn it into a
    standing approval — it can only relay a request for one.

ACTIONS

    folders   what is shared, what is suggested, what is pre-approved
    share     add a folder to the allowlist (refused for drives / system dirs)
    unshare   remove one
    plan      build a plan and return it (never executes)
    run       plan, then execute; writes are gated per step
    status    the current state, including any open confirmation
"""

from __future__ import annotations

import threading
import time

from core.features.computer_use import agent, gate, sandbox

# One run at a time per UI. Two concurrent agents over one Downloads folder is
# the fastest way to rename the same file twice.
_RUNNING: dict[int, bool] = {}
_LOCK = threading.Lock()

_ACTIONS = ("folders", "share", "unshare", "plan", "preview", "run", "status")


def _push(player, action: str, **payload) -> None:
    try:
        if player is not None and hasattr(player, "computer_use_push"):
            player.computer_use_push(action, payload)
    except Exception as exc:
        print(f"[ComputerUse] HUD push failed: {exc}")


def push_idle(player) -> None:
    """Let the HUD repaint from scratch (folder list, no active run)."""
    _push(player, "idle", **gate.status())


def _folders_text() -> str:
    state = gate.status()
    shared = state["folders"]
    if not shared:
        return ("No folders are shared with me yet, so I cannot read or change "
                "anything. Say 'share my Downloads folder' and I will ask nothing "
                "more.")
    lines = [f"• {p}" for p in shared]
    always = state["always_allow"]
    tail = f"\n{len(always)} command(s) pre-approved for this session." if always else ""
    return f"{len(shared)} shared folder(s):\n" + "\n".join(lines) + tail


def _fallback_note() -> str:
    """Why the plan is deterministic, said plainly and once.

    The user needs to know a limit was hit, not just that the plan looks simple:
    otherwise "it only made one step for a two-part request" reads like the
    feature is broken.
    """
    try:
        from core import llm
        if getattr(llm, "_quota_exhausted", False):
            return ("(Planned without the language model: the Gemini free-tier quota "
                    "for today is used up, so this is the conservative deterministic "
                    "plan. It resets on its own, or a billing key lifts the limit.)")
        if not llm.available():
            return "(No Gemini key configured, so this is the deterministic plan.)"
    except Exception:
        pass
    return ("(Planned without the language model — a conservative, deterministic "
            "plan.)")


def _do_plan(request_text: str, player) -> str:
    p = agent.plan(request_text)
    _push(player, "plan", **p.to_dict())
    if p.error:
        return p.error
    lines = [f"Plan for: {p.goal}", ""]
    for st in p.steps:
        lines.append(f"{st.n}. [{st.kind}] {st.purpose or '(no purpose given)'}")
    lines.append("")
    if p.source == "fallback":
        lines.append(_fallback_note())
    lines.append("Say 'run it' to execute. File changes will each ask for approval.")
    return "\n".join(lines)


def run(args: dict, player=None) -> str:
    """Execute one action. Never raises: the caller speaks the returned string."""
    action = str(args.get("action") or "plan").strip().lower()
    try:
        if action not in _ACTIONS:
            # Checked before anything else: otherwise an unknown action fell
            # through to "what should I do", which reads like the request was
            # merely vague instead of the action being wrong.
            return (f"Unknown Computer Use action '{action}'. Use one of: "
                    + ", ".join(_ACTIONS) + ".")

        if action == "folders":
            _push(player, "folders", **gate.status())
            return _folders_text()

        if action == "share":
            path = str(args.get("path") or "").strip()
            ok, msg = sandbox.add_folder(path)
            _push(player, "folders", **gate.status())
            return msg if ok else f"I can't share that: {msg}"

        if action == "unshare":
            path = str(args.get("path") or "").strip()
            ok, msg = sandbox.remove_folder(path)
            _push(player, "folders", **gate.status())
            return msg if ok else f"I can't unshare that: {msg}"

        if action == "status":
            state = gate.status()
            _push(player, "folders", **state)
            shared = len(state["folders"])
            running = bool(getattr(player, "_cu_running", False))
            return (f"{shared} shared folder(s); "
                    f"{'a run is in progress' if running else 'no run in progress'}; "
                    f"{'a confirmation is waiting on screen' if state['pending'] else 'nothing pending'}.")

        request_text = str(args.get("request") or args.get("task") or "").strip()
        if not request_text:
            return "What should I do on your computer?"

        if action in ("plan", "preview"):
            return _do_plan(request_text, player)

        if action == "run":
            if not sandbox.allowed_roots():
                return _folders_text()
            if args.get("dry_run"):
                return _do_plan(request_text, player)

            key = id(player)
            with _LOCK:
                if _RUNNING.get(key):
                    return ("A computer-use run is already in progress. Let it finish "
                            "or cancel it first.")
                _RUNNING[key] = True
            try:
                return _execute(request_text, player)
            finally:
                with _LOCK:
                    _RUNNING[key] = False

        return (f"Unknown Computer Use action '{action}'. Use one of: "
                + ", ".join(_ACTIONS) + ".")
    except Exception as exc:
        import traceback
        traceback.print_exc()
        return f"Computer Use failed on '{action}': {exc}"


def _execute(request_text: str, player) -> str:
    def progress(event: str, payload: dict) -> None:
        _push(player, event, **payload)

    def confirm_step(step):
        _push(player, "approval", step=step.to_dict(),
              title=gate.describe(step)[0])
        return gate.request(step)

    started = time.monotonic()
    result = agent.run(request_text, gate=confirm_step, progress=progress)
    _push(player, "result", **result.to_dict())

    if result.stopped:
        # The stop reason is often already the summary (a refusal at plan time).
        # Repeating it verbatim reads like a stutter, so it is only appended when
        # it adds something.
        reason = (result.stopped or "").strip()
        summary = (result.summary or "").strip()
        tail = "" if reason and reason in summary else f" I stopped at: {reason}"
        return f"{summary}{tail} ({time.monotonic() - started:.0f}s)"
    done = sum(1 for s in result.steps if s.status == "done")
    return f"{result.summary} ({done} step(s), {time.monotonic() - started:.0f}s)"
