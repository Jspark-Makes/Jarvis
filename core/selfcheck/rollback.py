# List snapshots and restore any of them. The undo half of the self-repair loop.
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

from core.selfcheck.fixer import SNAPSHOTS_DIR, validate_source_path


def list_snapshots() -> list:
    """Newest first. Returns (snapshot_path, target_path_or_None)."""
    if not SNAPSHOTS_DIR.exists():
        return []
    out = []
    for snap in sorted(SNAPSHOTS_DIR.glob("*.bak"), reverse=True):
        target = None
        meta = snap.with_suffix(snap.suffix + ".meta")
        if meta.exists():
            try:
                target = Path(json.loads(meta.read_text(encoding="utf-8"))["path"])
            except Exception:
                target = None
        out.append((snap, target))
    return out


def restore(snapshot) -> tuple:
    """Restore one snapshot back over its original file. Returns (ok, message)."""
    snap = Path(snapshot)
    root = SNAPSHOTS_DIR.resolve()
    if snap.is_absolute():
        return False, "use a snapshot file name from selfcheck_list"
    if snap.name != str(snap) or snap.suffix != ".bak":
        return False, "invalid snapshot name"
    snap = (root / snap.name).resolve()
    if not snap.is_relative_to(root):
        return False, "snapshot path escapes the snapshot store"
    if not snap.exists():
        return False, f"snapshot {snap} not found"
    meta = snap.with_suffix(snap.suffix + ".meta")
    if not meta.exists():
        return False, "no .meta sidecar for this snapshot; cannot determine target"
    try:
        target = validate_source_path(
            json.loads(meta.read_text(encoding="utf-8"))["path"]
        )
    except Exception as e:
        return False, f"invalid snapshot target: {e}"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent, prefix=f".{target.name}.restore-",
            suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
        shutil.copy2(snap, temporary)
        os.replace(temporary, target)
        temporary = None
    except Exception as e:
        return False, f"restore failed: {e}"
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return True, f"restored {target} from {snap.name}"
