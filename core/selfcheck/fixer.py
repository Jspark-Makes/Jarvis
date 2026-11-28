# Writes proposed fixes to a staging directory under data/selfcheck/proposals/.
# NEVER modifies source. Applying is a separate, explicit, snapshotted step in
# applier.py.
#
# NOTE ON QUOTING: the header-repair code below builds quote characters with
# chr(34) instead of writing them literally. This project has repeatedly hit the
# bug where a triple-quote written inside a single-quoted string gets mangled on
# save; constructing them at runtime sidesteps it entirely. That bug is one of
# the things this subsystem exists to find, so it would be embarrassing to ship.
from __future__ import annotations

import ast
import hashlib
import json
import re
import time
from dataclasses import dataclass, asdict
from pathlib import Path

from core.paths import data_path
from core.selfcheck.detector import Finding, ROOT

PROPOSALS_DIR = data_path("data", "selfcheck", "proposals", ".keep").parent
SNAPSHOTS_DIR = data_path("data", "selfcheck", "snapshots", ".keep").parent

QUOTE = chr(34)
TRIPLE = QUOTE * 3


@dataclass
class Proposal:
    id: str
    path: str
    kind: str
    reason: str
    original_sha: str
    patch_kind: str             # replace_file | note_only
    patch_payload: dict
    created_at: float

    def as_dict(self) -> dict:
        return asdict(self)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _rel(source_path: Path) -> str:
    try:
        return str(source_path.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(source_path)


def validate_source_path(source_path: str | Path) -> Path:
    """Resolve an existing Python source file and keep it inside the project."""
    root = ROOT.resolve()
    target = Path(source_path)
    if not target.is_absolute():
        target = root / target
    try:
        target = target.resolve(strict=True)
    except OSError as e:
        raise ValueError(f"source file cannot be resolved: {e}") from e
    if not target.is_relative_to(root):
        raise ValueError("self-repair is restricted to files inside the project")
    if target.suffix.lower() != ".py" or not target.is_file():
        raise ValueError("self-repair only supports existing Python source files")
    return target


def _proposal_path(prop_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{16}", str(prop_id)):
        raise ValueError("invalid proposal id")
    root = PROPOSALS_DIR.resolve()
    path = (root / f"{prop_id}.json").resolve()
    if not path.is_relative_to(root):
        raise ValueError("proposal path escapes the proposal store")
    return path


# ---------- deterministic fix: the recurring header-quote bug ----------

def stage_syntax_quote_fix(source_path: Path, original: str) -> Proposal:
    """Stage a fix for a header written with one quote instead of three.

    This is the only transformation treated as auto_safe, because it is
    deterministic and behavior-preserving: a bare string header with a missing
    quote pair is a syntax error, so the file currently does not run at all.
    Repairing the quote cannot change runtime behavior - there is no valid
    program it could conflict with.

    It is deliberately conservative: it only acts when the FIRST line is a bare
    string statement opened with a single quote, it validates that the repair
    parses, and it refuses anything else.
    """
    source_path = validate_source_path(source_path)
    if source_path.read_text(encoding="utf-8") != original:
        raise ValueError("source changed while the repair was being staged")
    try:
        ast.parse(original)
    except SyntaxError:
        pass
    else:
        raise ValueError("source already parses; refusing a syntax repair")
    lines = original.splitlines(keepends=True)
    if not lines:
        raise ValueError("empty file")

    first = lines[0]
    stripped = first.strip()
    if not stripped.startswith(QUOTE) or stripped.startswith(TRIPLE):
        raise ValueError("first line is not a single-quoted header")
    lead = len(stripped) - len(stripped.lstrip(QUOTE))
    if lead >= 3:
        raise ValueError("header already has a triple quote")

    # Repair BOTH ends. A file whose first line opened a header with one quote is
    # missing the matching close as well, so changing only the opening quotes
    # yields an unterminated triple-quoted string. The header ends at the first
    # top-level statement (def/class/import/from) or at end of file, whichever
    # comes first; the closing TRIPLE goes just before it.
    open_fixed = first.replace(QUOTE * lead, TRIPLE, 1)
    body = lines[1:]

    closer_index = len(body)
    for i, ln in enumerate(body):
        if ln[:1] not in (" ", "\t", "\n", "\r", "", "#") and \
                ln.lstrip().startswith(("def ", "class ", "import ", "from ")):
            closer_index = i
            break
    if closer_index > 0 and body[closer_index - 1].strip() == "":
        # Attach the close to the last non-blank header line rather than leaving
        # it floating after a blank line.
        insert_at = closer_index - 1
    else:
        insert_at = closer_index
    closed = body[:insert_at] + [TRIPLE + "\n"] + body[insert_at:]
    new_content = open_fixed + "".join(closed)

    # Prove the repair before offering it: never stage something that still fails.
    try:
        ast.parse(new_content)
    except SyntaxError as e:
        raise ValueError(f"repair did not produce valid Python: {e}")

    return Proposal(
        id=_hash(f"{source_path}:{original}"),
        path=_rel(source_path),
        kind="syntax_docstring_quote",
        reason="restore missing triple-quote on file header",
        original_sha=_hash(original),
        patch_kind="replace_file",
        patch_payload={"new_content": new_content},
        created_at=time.time(),
    )


def stage_note(source_path: Path, finding: Finding, note: str) -> Proposal:
    """Attach a written note to a finding - no code change proposed."""
    try:
        original = source_path.read_text(encoding="utf-8")
    except Exception:
        original = ""
    return Proposal(
        id=_hash(f"{source_path}:{finding.message}:{note}"),
        path=_rel(source_path),
        kind=finding.kind,
        reason=finding.fix_hint or "manual review",
        original_sha=_hash(original),
        patch_kind="note_only",
        patch_payload={"note": note, "line": finding.line},
        created_at=time.time(),
    )


# ---------- staging store ----------

def write_proposal(prop: Proposal) -> Path:
    PROPOSALS_DIR.mkdir(parents=True, exist_ok=True)
    out = _proposal_path(prop.id)
    out.write_text(json.dumps(prop.as_dict(), indent=2), encoding="utf-8")
    return out


def list_proposals() -> list:
    if not PROPOSALS_DIR.exists():
        return []
    out = []
    for p in sorted(PROPOSALS_DIR.glob("*.json")):
        try:
            out.append(Proposal(**json.loads(p.read_text(encoding="utf-8"))))
        except Exception:
            continue
    return out


def read_proposal(prop_id: str) -> Proposal | None:
    try:
        p = _proposal_path(prop_id)
    except ValueError:
        return None
    if not p.exists():
        return None
    try:
        return Proposal(**json.loads(p.read_text(encoding="utf-8")))
    except Exception:
        return None


def delete_proposal(prop_id: str) -> bool:
    try:
        p = _proposal_path(prop_id)
    except ValueError:
        return False
    if p.exists():
        p.unlink()
        return True
    return False
