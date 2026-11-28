# The ONLY module that writes to source files. It snapshots before every change,
# writes a .meta sidecar so rollback can find the target, and restores from the
# snapshot if the write itself fails.
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from core.selfcheck.fixer import (
    Proposal, SNAPSHOTS_DIR, _hash, read_proposal, delete_proposal,
    validate_source_path,
)


def _resolve(rel_path: str) -> Path:
    """Turn a project-relative path from a proposal into an absolute path."""
    return validate_source_path(rel_path)


def _snapshot(source: Path) -> Path:
    """Copy source into the snapshot store and record its real path in a sidecar."""
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = SNAPSHOTS_DIR / f"{source.name}.{stamp}.bak"
    # Never overwrite a snapshot from the same second.
    n = 1
    while dest.exists():
        dest = SNAPSHOTS_DIR / f"{source.name}.{stamp}.{n}.bak"
        n += 1
    shutil.copy2(source, dest)
    meta = dest.with_suffix(dest.suffix + ".meta")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=SNAPSHOTS_DIR,
            prefix=f".{meta.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps({"path": str(source)}))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, meta)
    except Exception:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    return dest


def apply_proposal(prop_id: str) -> tuple:
    """Apply a staged proposal. Returns (ok, message)."""
    prop = read_proposal(prop_id)
    if prop is None:
        return False, f"no proposal {prop_id}"
    if prop.patch_kind == "note_only":
        return False, "note-only proposals do not modify source"
    if prop.patch_kind != "replace_file":
        return False, f"unsupported patch_kind: {prop.patch_kind}"

    try:
        source = _resolve(prop.path)
    except ValueError as e:
        return False, f"refusing to apply: {e}"
    if not source.exists():
        return False, f"source {prop.path} no longer exists"

    try:
        original = source.read_text(encoding="utf-8")
    except Exception as e:
        return False, f"could not read source: {e}"

    # Refuse to apply against a file that changed after the proposal was staged:
    # a stale patch could clobber your edits. This is the reversibility principle
    # applied to source - we will not write over a state we never inspected.
    if _hash(original) != prop.original_sha:
        return False, "source changed since the proposal was staged - re-scan and re-stage"

    new_content = prop.patch_payload.get("new_content")
    if new_content is None:
        return False, "proposal has no new_content"

    # Re-validate before writing: the applier is the last line of defense.
    import ast
    try:
        ast.parse(new_content)
    except SyntaxError as e:
        return False, f"refusing to apply: result does not parse ({e})"

    try:
        compile(new_content, str(source), "exec")
    except (SyntaxError, ValueError) as e:
        return False, f"refusing to apply: result does not compile ({e})"

    snapshot = _snapshot(source)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=source.parent,
            prefix=f".{source.name}.selfcheck-", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(new_content)
            stream.flush()
            os.fsync(stream.fileno())
        shutil.copymode(source, temporary)
        os.replace(temporary, source)
        temporary = None
    except Exception as e:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        # Atomic replacement leaves the original intact on failure. Retain a
        # snapshot-based recovery path in case the platform partially replaced.
        try:
            if not source.exists() or source.read_bytes() != snapshot.read_bytes():
                shutil.copy2(snapshot, source)
            return False, f"apply failed and was rolled back: {e}"
        except Exception as e2:
            return False, f"apply failed AND rollback failed: {e} / {e2}"

    delete_proposal(prop_id)
    return True, f"applied to {prop.path}; snapshot at {snapshot.name}"


def preview_proposal(prop_id: str) -> tuple:
    """Show what a proposal would change, without changing anything."""
    prop = read_proposal(prop_id)
    if prop is None:
        return False, f"no proposal {prop_id}"
    if prop.patch_kind == "note_only":
        return True, prop.patch_payload.get("note", "(note)")
    try:
        source = _resolve(prop.path)
    except ValueError as e:
        return False, f"could not preview: {e}"
    try:
        original = source.read_text(encoding="utf-8")
    except Exception as e:
        return False, f"could not read source: {e}"
    new = prop.patch_payload.get("new_content", "")
    import difflib
    diff = difflib.unified_diff(
        original.splitlines(), new.splitlines(),
        fromfile=prop.path, tofile=prop.path + " (proposed)", lineterm="",
    )
    return True, "\n".join(diff) or "(no textual difference)"
