"""The security gate: every write is shown to the human before it happens.

WHY THIS REUSES core/confirm.py INSTEAD OF INVENTING A SECOND BANNER

    The brief describes a pop-up per generated command with "Allow Once" and
    "Always Allow". JARVIS already had exactly that mechanism for the
    irreversible actions it shipped with: the token is issued by the INTERFACE
    and the model cannot forge it (core/confirm.py explains why that distinction
    matters). Adding a parallel gate would mean two places to get wrong.

    What this module adds on top:

      request()  wraps one step in a confirmation that names the exact payload,
                 and offers the third button only when the command is not a
                 machine-state change.
      status()   what is shared, what is pre-approved, whether a prompt is open.
      abort()    clears a pending prompt when a run is cancelled, so the banner
                 cannot outlive the thing it was asking about.

TWO RULES THAT MATTER

    1.  The banner shows the ACTUAL command or code, not a paraphrase. The user is
        approving something that will run on their machine; a summary they cannot
        verify invites a click.
    2.  A `system` step is never covered by "Always Allow". The button is not even
        offered for it. The user can still approve it, but each time, individually,
        and the banner says why.
"""

from __future__ import annotations

import threading

from core import confirm
from core.features.computer_use import sandbox

# How long the agent waits for a human. The agent runs on a worker thread while
# the model waits for its tool result, so this bounds the whole run: past it the
# step is refused rather than silently executed.
DEFAULT_WAIT = 120.0


def describe(step) -> tuple[str, str]:
    """The banner's title and detail for one step."""
    if step.kind == "shell":
        risk = sandbox.classify_command(step.command)
        title = f"Computer Use — run a command ({risk.level})"
        lines = [step.purpose or "A step in the plan", "", step.command, ""]
        if risk.reasons:
            lines.append("Why it asks: " + "; ".join(risk.reasons))
        if risk.level == sandbox.SYSTEM:
            lines.append("This changes machine state, so 'Always Allow' is not offered.")
        elif risk.level == sandbox.WRITE:
            lines.append("Allow Once runs it this time; Always Allow runs this exact "
                         "command again without asking.")
        return title, "\n".join(lines)
    title = "Computer Use — run a script"
    head = step.code.strip().splitlines()
    preview = "\n".join(head[:24]) + ("\n…" if len(head) > 24 else "")
    return title, (f"{step.purpose or 'A step in the plan'}\n\n"
                   f"This Python runs in a separate interpreter, inside your shared "
                   f"folders:\n\n{preview}\n\n"
                   f"Nothing outside the shared folders is reachable from it.")


def request(step, wait: float = DEFAULT_WAIT) -> tuple[bool, str]:
    """Ask the human. Returns (allowed, reason_on_refusal).

    Called on the agent's worker thread. core.confirm hands the banner to the UI
    and returns immediately; the stored callable releases this thread when the
    user answers, which is the same handshake seen from the other side.
    """
    if sandbox.is_always_allowed(getattr(step, "command", "")):
        return True, "previously allowed for this session"

    if confirm.pending_title():
        return False, ("Another confirmation is already on screen, so I have not run "
                       "this step. Resolve the open prompt first.")

    # The third button is offered only where it is honest: file writes.
    allow_always = (step.kind == "shell"
                    and sandbox.classify_command(step.command).level == sandbox.WRITE)

    title, body = describe(step)
    answered = threading.Event()

    def _on_confirm() -> str:
        answered.set()
        return ""

    def _on_always() -> None:
        sandbox.grant_always(step.command)

    pending = confirm.request(
        key=f"computer_use_{getattr(step, 'n', 0)}",
        title=title,
        detail=body,
        run=_on_confirm,
        allow_always=allow_always,
        on_always=_on_always,
    )
    if "CONFIRMATION_PENDING" not in pending:
        return False, pending

    if not answered.wait(wait):
        # Clear the banner so it cannot be answered after the run gave up.
        confirm.resolve(False)
        return False, f"No answer within {int(wait)} seconds, so I did not run it."
    return True, ""


def abort() -> None:
    """Cancel any open prompt (run cancelled or timed out at the loop level)."""
    if confirm.pending_title():
        confirm.resolve(False)


def status() -> dict:
    cfg = sandbox.load_config()
    return {
        "folders": cfg.get("folders", []),
        "suggested": cfg.get("suggested", []),
        "always_allow": cfg.get("always_allow", []),
        "pending": confirm.pending_title(),
        "wait_seconds": DEFAULT_WAIT,
    }
