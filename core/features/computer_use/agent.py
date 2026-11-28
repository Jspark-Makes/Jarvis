"""The agent loop: Planner -> Executor -> Critic.

WHY THREE ROLES AND NOT ONE PROMPT

    One prompt that "plans and then does" produces a plan nobody checks. The
    example in the brief — "find receipts, name them by date, move them to an
    Invoice folder" — is exactly where a single agent fails quietly: it renames
    the first file, never notices the sixth had no date in it, and reports
    success. Splitting the roles gives the loop a place to notice.

      Planner   reads the request and a shallow inventory of the shared folders,
                and returns a typed plan: ordered steps, each with a kind, a
                target and a purpose. It never executes anything.
      Executor  carries out ONE step and returns an Observation. It makes no
                judgement; it also re-runs the safety check itself, because a
                plan is data and the gate must not depend on the planner having
                been honest.
      Critic    reads the observation and answers one question: did that step
                achieve what it was for? Continue, repair, or stop.

    Repair is bounded (MAX_REPAIRS per step, MAX_STEPS overall). A loop that
    cannot converge is a loop that will happily rename 2000 files wrongly.

FAILURE POLICY: STOP, DO NOT IMPROVISE

    When a step fails, the default is to stop and report — not to invent a
    different way to do it. Improvisation on a filesystem is how "move my
    receipts" becomes "delete my receipts". The only repair allowed is one more
    attempt at the SAME step with a corrected command, and only when the critic
    says the correction is safe and inside the sandbox.

THE MODEL IS OPTIONAL

    Every LLM call has a deterministic fallback that handles the common shapes
    (find by pattern, rename by date, move to a folder). With no API key, on a
    rate limit, or with a malformed reply, the loop still runs those — so the
    feature degrades to a smaller, honest agent instead of an error message.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional

from core.features.computer_use import sandbox

MAX_STEPS = 12
MAX_REPAIRS = 1

# Step kinds the executor knows how to perform. Anything else is a planning
# error, not something to guess at.
KINDS = ("inspect", "shell", "python", "note")

SYSTEM_PLANNER = r"""You are the PLANNER for a local computer-use agent.

Turn the user's request into a short, ordered plan of steps. You do NOT run
anything; you describe what must happen.

Rules:
- Prefer one `python` step over several shell steps when the work is file
  logic (filtering, parsing dates, renaming, moving many files at once): one
  correct script is easier for the critic to verify than eight commands.
- Use `shell` only for simple enumeration or a single file operation.
- Use `inspect` to look before you leap when the request depends on content
  you have not seen.
- Every path must live inside the shared folders listed below. Use absolute
  paths. Never write to a path outside them.
- Never propose deleting anything unless the user asked for deletion.
- Do not propose installing software, changing services or editing the registry.
- Keep the plan under 8 steps.

WINDOWS PATHS INSIDE PYTHON ARE A SYNTAX TRAP:
  In a `python` step, a backslash in a string is an escape character. Writing
  "C:\Users\me\Documents" is a SyntaxError (\U starts a unicode escape) and the
  whole step dies before it runs. ALWAYS use one of these two forms:
      Path(r"C:\Users\me\Documents")      # raw string, double backslashes
      Path("C:/Users/me/Documents")        # forward slashes also work on Windows
  Prefer forward slashes: they need no escaping at all.
  Then call .compile() in your head: every string literal in the script must be
  valid Python. A step that cannot be parsed has done nothing.

Return ONLY JSON:
{"goal": "...", "steps": [{"n": 1, "kind": "inspect|shell|python",
   "purpose": "one sentence: what this achieves",
   "command": "the shell command, for kind=shell",
   "code": "the python source, for kind=python",
   "path": "absolute path, for kind=inspect"}]}
"""

SYSTEM_CRITIC = r"""You are the CRITIC for a local computer-use agent.

You are shown one step, what it was for, and what actually happened. Decide
whether the step achieved its purpose.

Answer ONLY JSON:
{"verdict": "continue|repair|stop",
 "reason": "one short sentence",
 "repair_command": "shell command if verdict=repair",
 "repair_code": "python source if verdict=repair"}

Rules:
- continue: the observation shows the step did what it was for.
- repair: it did not, and you know a corrected version of THIS SAME step. At
  most one repair is allowed.
- stop: it failed in a way you cannot correct, it did something unexpected, or
  the observation contradicts the goal.
- Never propose a repair that touches a path outside the shared folders, or one
  that deletes data the user did not ask to delete. When unsure, stop.

SILENT SUCCESS IS NORMAL, NOT FAILURE:
- A command that succeeds and prints nothing (mkdir, Move-Item, Copy, a rename)
  has NOT failed. Filesystem commands are silent by design, so an empty
  observation with a zero exit code means "no news", not "no work".
- Do not stop merely because you cannot see the effect. If verification
  matters, answer "continue"; the next step or the final report can check.
  Stopping a run that actually worked is worse than a report that says the
  effect was not independently verified.
- Only an explicit error, a non-zero exit, or output that contradicts the
  purpose warrants "repair" or "stop".
"""

SYSTEM_SYNTHESIS = """Summarise the finished run for the user in at most three
short sentences: what was done, how many items, and anything they should check.
No preamble, no list of every file. If something failed, say so plainly."""


@dataclass
class Step:
    n: int
    kind: str
    purpose: str = ""
    command: str = ""
    code: str = ""
    path: str = ""
    status: str = "pending"      # pending | running | done | failed | blocked | skipped
    observation: str = ""
    detail: str = ""
    repairs: int = 0
    seconds: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Plan:
    goal: str
    steps: list[Step]
    source: str = "model"
    error: str = ""

    def to_dict(self) -> dict:
        return {"goal": self.goal, "source": self.source, "error": self.error,
                "steps": [s.to_dict() for s in self.steps]}


# ── model access ────────────────────────────


_WARNED = [False]


def _llm(prompt: str, system: str, timeout: int = 90) -> Optional[str]:
    """One completion from Gemini. None on any failure.

    Gemini only. There was briefly an OpenRouter fallback here, and it was
    wrong in practice: the key in this installation is rejected (401 "User not
    found"), so every time Gemini was slow the run dropped to a planner that
    could not handle the request, and the user saw an unrelated 401 instead of
    the plan they asked for. One provider, and a deterministic fallback that
    says so, is clearer than a silent downgrade.

    The warning prints once per process; it used to print four times per run
    (planner, two critics, synthesis), which buried the message it was for.
    """
    try:
        from core.llm import ask
        text = ask(prompt, system=system, timeout=timeout)
        if text:
            return text
        message = 'no usable model'
    except Exception as exc:  # missing SDK, network, malformed reply
        message = f'{type(exc).__name__}: {exc}'

    if not _WARNED[0]:
        _WARNED[0] = True
        print(f'[ComputerUse] {message}; using the deterministic planner.')
    return None


def _json_from(text: Optional[str]) -> Optional[dict]:
    """Pull the first JSON object out of a model reply, fences and prose included."""
    if not text:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    for candidate in (cleaned,):
        try:
            obj = json.loads(candidate)
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            pass
    start, depth, in_str, escape = None, 0, False, False
    for i, ch in enumerate(cleaned):
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if start is None:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    obj = json.loads(cleaned[start:i + 1])
                    return obj if isinstance(obj, dict) else None
                except json.JSONDecodeError:
                    start = None
    return None


# ── planning ────────────────────────────────


# A DESTINATION is introduced by "into" / "to"; a SOURCE by "in" / "from".
# They must be separate patterns. With one shared pattern, "in my Documents
# folder" (the source) was read as the destination, so "move the PDFs in
# Documents to an Invoice folder" targeted Documents and created nothing.
#
# Both word orders are covered: "into an Invoice folder" (name before the word
# folder) and "a folder called Taxes" (name after it). The article is excluded
# from the name, because matching "a " produced a destination literally called
# "A".
_NAME = r"([A-Za-z][\w -]{1,40}?)"
_TAIL = r"\b(?=\s*(?:folder|directory)|\s*$)"
_NAMED_TO_FOLDER = re.compile(
    "|".join((
        r"\b(?:into|to)\s+(?:my\s+)?(?:the\s+|an?\s+)?(?:folder\s+)?(?:called\s+|named\s+)?"
        + _NAME + _TAIL,
        r"\b(?:folder|directory)\s+(?:called|named)\s+" + _NAME + r"\b",
    )),
    re.IGNORECASE,
)
_NAMED_FOLDER = re.compile(
    "|".join((
        r"\b(?:in|inside|from|within)\s+(?:my\s+)?(?:the\s+|an?\s+)?(?:folder\s+)?(?:called\s+|named\s+)?"
        + _NAME + _TAIL,
    )),
    re.IGNORECASE,
)

_EXTENSION = re.compile(r"\b([a-z]{2,5})\s+files?\b", re.IGNORECASE)
_KNOWN_EXT = {
    "pdf": ".pdf", "image": ".jpg", "images": ".jpg", "photo": ".jpg",
    "photos": ".jpg", "png": ".png", "jpg": ".jpg", "jpeg": ".jpeg",
    "receipt": ".pdf", "receipts": ".pdf", "invoice": ".pdf", "invoices": ".pdf",
    "text": ".txt", "csv": ".csv", "excel": ".xlsx", "word": ".docx",
    "video": ".mp4", "music": ".mp3", "audio": ".mp3", "zip": ".zip",
}


def _roots() -> list[Path]:
    return sandbox.allowed_roots()


def _outside_destination(text: str) -> str:
    """The first absolute path in `text` outside every shared folder.

    Used to explain a refusal instead of pretending to plan: when the only path the
    user names is somewhere the sandbox forbids, a vague inspect step reads as if
    the agent will carry it out.
    """
    for token in sandbox.paths_in_text(text):
        try:
            sandbox.resolve_in_sandbox(token)
        except sandbox.OutsideSandbox:
            return token
        except Exception:
            continue
    return ""


def _name_filter(text: str) -> str:
    """A regex over file names for phrases like "only the ones whose name
    mentions a year". Empty string = no filter.

    Deliberately narrow: recognises a handful of properties people actually
    filter by. Anything else returns "" and the plan keeps every file of
    the right type — missing a filter is better than dropping files the
    user wanted.
    """
    low = (text or "").lower()
    if re.search(r"\b(name[ds]?\s+(?:mentions?|contains?|has|with)|that\s+have|whose\s+name)\b", low):
        if re.search(r"\byear|date|20\d\d\b", low):
            return r"\d{4}"
        if re.search(r"\binvoice|receipt\b", low):
            return r"invoice|receipt"
    if re.search(r"\bcontaining|with the word\b", low):
        m = re.search(r"\b(?:containing|with the word)\s+[\"\']?([\w -]{2,30})[\"\']?", low)
        if m:
            return re.escape(m.group(1).strip())
    return ""


def fallback_plan(request: str) -> Plan:
    """A deterministic plan for the common shapes, used when the model is silent.

    This is not an attempt to parse arbitrary English. It recognises the three
    operations the brief itself names — find by type or name, rename by date,
    move into a folder — and otherwise returns a single inspect step, which is
    the honest answer: look, then ask.
    """
    text = (request or "").strip()
    low = text.lower()
    roots = _roots()
    if not roots:
        return Plan(goal=text, steps=[], source="fallback",
                    error="No folder is shared with me. Add one first.")

    ext = None
    for word, suffix in _KNOWN_EXT.items():
        if re.search(rf"\b{re.escape(word)}\b", low):
            ext = suffix
            break
    # The destination ("move them to an Invoice folder") and the source ("in my
    # Downloads folder") are two different mentions; taking the first one found
    # moved the files into a subfolder of themselves.
    named = None
    for m in _NAMED_TO_FOLDER.finditer(text):
        # The alternation has TWO branches with different group numbers, so the
        # folder name may be in group 1 ("into an Invoice folder") or group 2
        # ("a folder called Taxes"). Taking group(1) alone silently ignored the
        # second shape.
        word = next((g for g in m.groups() if g and g.strip()), "").strip()
        if not word or word.lower() in ("the", "a", "an", "this", "that", "folder"):
            continue
        # "into a folder called Taxes" ALSO matches the first branch as "into a ",
        # which handed back the bare article "a". A one-character candidate is
        # never a folder name; keep looking for the real one further on.
        if len(word) < 2:
            continue
        # "...into a folder called Taxes" states the name explicitly. Prefer that
        # match outright, whatever order the two branches fire in.
        named = word
        break
    source_named = None
    for m in _NAMED_FOLDER.finditer(text):
        word = next((g for g in m.groups() if g and g.strip()), "").strip()
        if not word or len(word) < 2:
            continue
        if word.lower() in ("the", "a", "an", "this", "that", "down", "back"):
            continue
        # "a folder called Taxes" is the DESTINATION, never a source to read.
        if re.search(r"\bcalled\s+" + re.escape(word) + r"\b", text, re.IGNORECASE):
            continue
        # The destination label is not a source: in "move pdf files in Downloads
        # to an Invoice folder", <code>_NAMED_FOLDER</code> matches "move pdf files in
        # Downloads" and "to an Invoice". Skipping the destination keeps the
        # source as the folder actually being read.
        if named and word.lower() == named.lower():
            continue
        source_named = word
        break

    # "name them by date" and "whose name mentions a year" both mean a rename, but
    # a plain `\bname them\b` missed the second: the phrasing is "name", not
    # "name them". Renaming is the operation whenever the request talks about how
    # files should be NAMED, including the date-prefix case this project ships.
    wants_rename = bool(re.search(
        r"\b(rename|renaming|name them|named by|name by|label|labe?lled)\b"
        r"|\bby date\b|\bname\b.{0,24}\b(date|month|year|number)\b",
        low,
    ))
    wants_move = bool(re.search(r"\b(move|put|copy|organise|organize|file them|sort)\b", low))
    wants_find = bool(re.search(r"\b(find|search|locate|look for|list)\b", low))

    if not (ext or named):
        if wants_find:
            return Plan(goal=text, steps=[Step(1, "inspect", purpose="See what is there",
                                               path=str(roots[0]))],
                        source="fallback")
        # A request naming only a destination outside the sandbox ("move
        # everything to C:\Windows") gets an explicit refusal instead of a
        # vague inspect step. The planner will not route around the sandbox, so
        # saying why is the honest answer.
        outside = _outside_destination(text)
        if outside:
            return Plan(goal=text, steps=[], source="fallback",
                        error=(f"I will not write to {outside}: it is outside the "
                               f"folders you shared. Share that folder first, or "
                               f"name a destination inside one of them."))
        return Plan(goal=text, steps=[Step(1, "inspect", purpose="See what is there",
                                           path=str(roots[0]))], source="fallback")

    source_root = roots[0]
    # A source folder the user names by label is matched against the shared
    # folders ("my Downloads folder" -> the shared .../Downloads), never invented
    # as a path. This also stops "move them to an Invoice folder" from being read
    # as "read the Invoice folder": the destination label is only a destination.
    if source_named:
        match = next((r for r in roots if r.name.lower() == source_named.lower()), None)
        if match is not None:
            source_root = match
    # A destination label is a NEW folder inside the source, unless it already
    # exists as a shared folder.
    dest = source_root
    if named and wants_move:
        existing = next((r for r in roots if r.name.lower() == named.lower()), None)
        dest = existing or (source_root / named)

    code = _fallback_script(str(source_root), str(dest), ext, wants_rename,
                        wants_move, _name_filter(text))
    purpose_bits = ["Find"]
    purpose_bits.append(f"{ext} files" if ext else "matching files")
    if wants_rename:
        purpose_bits.append("rename them by date")
    if wants_move and named:
        purpose_bits.append(f"move them into {named}")
    return Plan(
        goal=text,
        steps=[Step(1, "inspect", purpose="Inventory the source folder",
                    path=str(source_root)),
               Step(2, "python", purpose=", ".join(purpose_bits), code=code)],
        source="fallback",
    )


def _fallback_script(root: str, dest: str, ext, rename: bool, move: bool,
                     filter_pattern: str = "") -> str:
    """Render and compile-check the deterministic organising step.

    The template lives in templates/organize_files.py, written with ordinary
    braces and regexes. The CODE begins at the first `import` line: everything
    above it is the template's own documentation and is deliberately NOT sent
    to the subprocess. Sending it was a real bug: the docstring executed as the
    module's first statement, so the child printed it as its output and the
    plan's payload was a page of prose instead of a script.

    Dry-run by default: the executor sets JARVIS_GO=1 only for an approved
    run, so a plan preview never touches disk. The rendered source is compiled
    here, before it can ever reach a subprocess — a quoting mistake then
    surfaces as a failed step with a readable message instead of a child
    SyntaxError mid-run.
    """
    here = Path(__file__).parent
    template = (here / "templates" / "organize_files.py").read_text(encoding="utf-8")
    marker = "\nimport os"
    cut = template.find(marker)
    if cut < 0:
        raise RuntimeError("organize_files.py template has no import block")
    # FILTER is a regex over the file name; empty means no filter. Quotes are
    # stripped because the caller passes a shell-ish pattern, and a backslash
    # here would escape the closing quote.
    filter_literal = "None" if not filter_pattern.strip() else repr(filter_pattern.strip().strip('"'))
    source = template[cut + 1:] % {
        "root": root.replace("\\", "/"),
        "dest": dest.replace("\\", "/"),
        "ext": "None" if ext is None else repr(ext),
        "rename": bool(rename),
        "move": bool(move),
        "filter": filter_literal,
    }
    compile(source, "<organize_files>", "exec")
    return source


def plan(request: str, allow_model: bool = True) -> Plan:
    """Turn a natural-language request into a plan."""
    roots = _roots()
    if not roots:
        return Plan(goal=request, steps=[], source="none",
                    error="No folder is shared with me yet.")

    prompt = (f"SHARED FOLDERS (absolute paths):\n"
              + "\n".join(str(r) for r in roots)
              + f"\n\nWHAT IS IN THEM (shallow):\n{sandbox.inventory(60)}"
              + f"\n\nUSER REQUEST:\n{request}")

    if allow_model:
        # Failure here must degrade, not propagate: the deterministic planner
        # below is the whole reason this function is safe to call with a dead
        # key, a rate limit or no network.
        try:
            reply = _llm(prompt, SYSTEM_PLANNER)
        except Exception as exc:
            print(f"[ComputerUse] planner model failed: {exc}")
            reply = None
        data = _json_from(reply)
        if data and isinstance(data.get("steps"), list) and data["steps"]:
            steps: list[Step] = []
            for i, raw in enumerate(data["steps"][:MAX_STEPS], start=1):
                if not isinstance(raw, dict):
                    continue
                kind = str(raw.get("kind", "note")).strip().lower()
                if kind not in KINDS:
                    kind = "note"
                steps.append(Step(
                    n=i, kind=kind,
                    purpose=str(raw.get("purpose") or "").strip(),
                    command=str(raw.get("command") or "").strip(),
                    code=str(raw.get("code") or "").strip(),
                    path=str(raw.get("path") or "").strip(),
                ))
            if steps:
                return Plan(goal=str(data.get("goal") or request), steps=steps,
                            source="model")

    return fallback_plan(request)


# ── execution ───────────────────────────────

GateResult = tuple[bool, str]


def execute(step: Step, gate: Optional[Callable[[Step], GateResult]] = None,
            timeout: int = sandbox.DEFAULT_TIMEOUT) -> Step:
    """Run one step. `gate` decides whether a risky step may proceed.

    The gate is called for anything that is not `safe`, and its decision is
    final: this function has no path that runs a `system`/`blocked` step on its
    own authority, so a caller that passes no gate can only ever run read-only
    work.
    """
    step.status = "running"
    started = time.monotonic()
    try:
        if step.kind == "note":
            step.status = "done"
            step.observation = step.purpose or "noted"
            return step

        if step.kind == "inspect":
            target = sandbox.resolve_in_sandbox(step.path or str(_roots()[0]))
            if target.is_dir():
                entries = sorted(target.iterdir(), key=lambda p: p.name.lower())[:200]
                lines = []
                for entry in entries:
                    if entry.is_dir():
                        lines.append(f"dir  {entry.name}/")
                    else:
                        try:
                            lines.append(f"file {entry.name} ({entry.stat().st_size:,} B)")
                        except OSError:
                            lines.append(f"file {entry.name}")
                step.observation = (f"{len(entries)} entr(ies) in {target}:\n"
                                    + "\n".join(lines))
            else:
                size = target.stat().st_size
                preview = ""
                if size <= 4000 and target.suffix.lower() in (
                        ".txt", ".md", ".csv", ".json", ".log"):
                    preview = "\n" + target.read_text(encoding="utf-8", errors="replace")[:1500]
                step.observation = f"{target.name}: {size:,} B{preview}"
            step.status = "done"
            return step

        if step.kind in ("shell", "python"):
            payload = step.command if step.kind == "shell" else step.code
            if not payload.strip():
                step.status = "failed"
                step.observation = f"Step {step.n} has no {step.kind} payload."
                return step

            # Containment before the gate: a step that reaches outside the shared
            # folders is refused even if the user would have approved it, because
            # the approval prompt cannot show them a path they did not expect.
            if step.kind == "shell":
                for token in sandbox.paths_in_text(step.command):
                    try:
                        sandbox.resolve_in_sandbox(token)
                    except sandbox.OutsideSandbox as exc:
                        step.status = "blocked"
                        step.observation = str(exc)
                        return step
                risk = sandbox.classify_command(step.command)
            else:
                risk = sandbox.Risk(sandbox.WRITE, ["runs Python"])

            if risk.level == sandbox.BLOCKED:
                step.status = "blocked"
                step.observation = ("Refused by the safety classifier: "
                                    + "; ".join(risk.reasons))
                return step

            if risk.level != sandbox.SAFE and gate is not None:
                allowed, why = gate(step)
                if not allowed:
                    step.status = "blocked"
                    step.observation = why or "The user did not approve this step."
                    return step
            elif risk.level != sandbox.SAFE and gate is None:
                step.status = "blocked"
                step.observation = ("This step needs your approval and there is no "
                                    "confirmation interface available.")
                return step

            obs = (sandbox.run_shell(step.command, timeout=timeout)
                   if step.kind == "shell"
                   else sandbox.run_python(step.code, timeout=timeout,
                                           env={"JARVIS_GO": "1"}))
            step.observation = obs.text()
            step.status = "done" if obs.ok else "failed"
            if not step.observation:
                step.observation = ("(no output)" if obs.ok
                                    else f"exit code {obs.code}, no output")
            return step

        step.status = "failed"
        step.observation = f"Unknown step kind '{step.kind}'."
        return step
    except FileNotFoundError as exc:
        step.status = "failed"
        step.observation = f"Not found: {exc}"
        return step
    except sandbox.OutsideSandbox as exc:
        step.status = "blocked"
        step.observation = str(exc)
        return step
    except Exception as exc:
        step.status = "failed"
        step.observation = f"{type(exc).__name__}: {exc}"
        return step
    finally:
        step.seconds = time.monotonic() - started


def critique(step: Step, goal: str, allow_model: bool = True) -> dict:
    """Did the step do what it was for?

    Deterministic first: a non-zero exit or a refusal IS a failure, and asking a
    model to overturn that is how a broken run gets reported as a success. The
    model is consulted only for the grey area — success exit code, but the
    output may not match the purpose.
    """
    if step.status == "blocked":
        return {"verdict": "stop", "reason": step.observation}
    if step.status == "failed":
        failed = True
    else:
        failed = False
    if not allow_model:
        return {"verdict": "stop" if failed else "continue",
                "reason": "step failed" if failed else "ok"}

    prompt = (f"GOAL: {goal}\n\nSTEP {step.n} ({step.kind}) was meant to: "
              f"{step.purpose or 'achieve the goal'}\n\n"
              f"RESULT (status {step.status}):\n{step.observation[:4000]}")
    data = _json_from(_llm(prompt, SYSTEM_CRITIC)) if allow_model else None
    if not data:
        return {"verdict": "stop" if failed else "continue",
                "reason": "critic unavailable"}
    verdict = str(data.get("verdict", "")).strip().lower()
    if verdict not in ("continue", "repair", "stop"):
        verdict = "stop" if failed else "continue"
    if failed and verdict == "continue":
        # A failed exit code is never "continue": that is the exact lie the
        # critic exists to prevent.
        verdict = "stop"
    return {
        "verdict": verdict,
        "reason": str(data.get("reason") or "").strip(),
        "repair_command": str(data.get("repair_command") or "").strip(),
        "repair_code": str(data.get("repair_code") or "").strip(),
    }


def synthesize(goal: str, steps: list[Step], allow_model: bool = True) -> str:
    done = [s for s in steps if s.status == "done"]
    failed = [s for s in steps if s.status in ("failed", "blocked")]
    summary_data = "\n".join(
        f"- step {s.n} [{s.status}] {s.purpose}: {s.observation[:300]}"
        for s in steps
    )
    if allow_model:
        text = _llm(f"GOAL: {goal}\n\nSTEPS:\n{summary_data}", SYSTEM_SYNTHESIS, timeout=45)
        if text:
            return " ".join(text.split())
    if failed and not done:
        return (f"I could not finish: {failed[0].purpose or 'a step'} failed — "
                f"{failed[0].observation[:200]}")
    head = f"Done: {len(done)} step(s) completed"
    if failed:
        head += f", {len(failed)} stopped ({failed[0].observation[:120]})"
    return head + "."


@dataclass
class Run:
    request: str
    plan: Plan
    steps: list[Step] = field(default_factory=list)
    summary: str = ""
    stopped: str = ""
    seconds: float = 0.0
    run_id: str = ""

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id, "request": self.request,
            "goal": self.plan.goal, "source": self.plan.source,
            "summary": self.summary, "stopped": self.stopped,
            "seconds": round(self.seconds, 2),
            "steps": [s.to_dict() for s in (self.steps or self.plan.steps)],
        }


def run(request: str,
        gate: Optional[Callable[[Step], GateResult]] = None,
        progress: Optional[Callable[[str, dict], None]] = None,
        allow_model: bool = True) -> Run:
    """Plan, execute and critique until done, stopped, or out of budget."""
    started = time.monotonic()
    p = plan(request, allow_model=allow_model)
    run_obj = Run(request=request, plan=p, steps=list(p.steps),
                  run_id=f"cu-{int(time.time())}")

    if p.error:
        run_obj.stopped = p.error
        run_obj.summary = p.error
        return run_obj

    def emit(event: str, **payload) -> None:
        if progress:
            try:
                progress(event, payload)
            except Exception:
                pass

    emit("plan", **run_obj.to_dict())
    for step in run_obj.steps:
        execute(step, gate=gate)
        emit("step", run_id=run_obj.run_id, step=step.to_dict())

        verdict = critique(step, p.goal, allow_model=allow_model)
        if verdict["verdict"] == "repair" and step.repairs < MAX_REPAIRS:
            step.repairs += 1
            repair = Step(n=step.n, kind=step.kind, purpose=step.purpose,
                          command=verdict.get("repair_command", ""),
                          code=verdict.get("repair_code", ""))
            if repair.command or repair.code:
                emit("repair", run_id=run_obj.run_id, step=step.to_dict(),
                     reason=verdict.get("reason", ""))
                execute(repair, gate=gate)
                step.observation += f"\n[repair] {repair.observation[:1000]}"
                step.status = repair.status
                emit("step", run_id=run_obj.run_id, step=step.to_dict())
                verdict = critique(step, p.goal, allow_model=False)
        if verdict["verdict"] == "stop":
            run_obj.stopped = verdict.get("reason") or step.observation
            break

    run_obj.summary = synthesize(p.goal, run_obj.steps, allow_model=allow_model)
    run_obj.seconds = time.monotonic() - started
    emit("done", **run_obj.to_dict())
    return run_obj
