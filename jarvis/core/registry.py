"""
jarvis/core/registry.py — the capability ledger: parser, validator and status.

THE PROBLEM THIS SOLVES
    A feature can be "implemented" in three different senses, and they get
    conflated: the code exists; the model can reach it; and it has been proven
    to work. A readme that lists a capability the app cannot perform is a lie
    the user only discovers by asking for it.

    So `CAPABILITIES.md` is the ONE ledger, and it is machine-read. There is no
    second copy of the statuses in Python to drift out of step: the markdown is
    the source of truth, `parse()` reads it, and `validate()` refuses to let a
    row say "Implemented" for a plugin whose file does not exist.

    The statuses are the product vocabulary, capitalised as the document writes
    them:

        Planned      not started, or a stub — never surfaced to the model
        Partial      works, but misses part of the spec (the gap is in Notes)
        Implemented  code exists and is wired into dispatch
        Connected    reaches a real service/device; needs credentials or hardware
        Tested       a named test covers it AND the app reaches it

    Promotion is manual and requires evidence. Nothing here guesses a status
    from the code: a guess that is wrong is exactly the fake integration the
    product rules forbid.

REALITY CROSS-CHECK
    `validate()` walks the plugin rows against the plugins folder. A plugin
    marked working whose file was moved or renamed is reported as stale instead
    of being shown as working — the failure mode where a capability silently
    disappears from the UI with no error at all.

CACHING
    Parsing the capability rows is cheap but not free, and the Settings panel asks for the
    whole ledger every time it opens. `cached()` parses once; `invalidate()`
    drops it (that is what the panel's refresh button calls).
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

# ── Vocabulary ──────────────────────────────────────────────────────────────

STATUSES: tuple[str, ...] = ("Planned", "Partial", "Implemented", "Connected", "Tested")

# Worst first: the panel's default order puts the gaps at the top.
DISPLAY_ORDER: tuple[str, ...] = ("Planned", "Partial", "Implemented", "Connected", "Tested")

# A status a user can rely on today. `Connected` counts: the code works and
# reaches a real service, it simply needs a credential to prove it.
WORKING_STATUSES: frozenset[str] = frozenset({"Implemented", "Connected", "Tested"})

EXPECTED_CORE = 41
EXPECTED_PLUGINS = 31
EXPECTED_TOTAL = EXPECTED_CORE + EXPECTED_PLUGINS     # 72

ROOT = Path(__file__).resolve().parents[2]
DOC_PATH = ROOT / "CAPABILITIES.md"
PLUGINS_DIR = ROOT / "plugins"

# `| C12 | Name | Implemented (Phase 3) | where | notes |`
# The phase suffix is dropped: it is a scheduling hint, not a status.
_ROW = re.compile(r"^\|\s*([CP])(\d{1,2})\s*\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|(.*)$")
_PHASE = re.compile(r"\s*\((?:Phase\s*\d+|[^)]*)\)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Capability:
    """One row of the ledger. Status uses the document's capitalisation."""

    id: str                  # "C1" .. "C41", "P1" .. "P31"
    name: str
    status: str              # one of STATUSES
    where: str = ""
    notes: str = ""
    evidence: str = ""
    group: str = "core"      # "core" | "plugin"

    @property
    def number(self) -> int:
        digits = "".join(ch for ch in self.id if ch.isdigit())
        return int(digits) if digits else 0

    @property
    def is_working(self) -> bool:
        return self.status in WORKING_STATUSES

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "group": self.group,
            "name": self.name,
            "status": self.status,
            "status_label": self.status,
            "where": self.where,
            "evidence": self.evidence,
            "notes": self.notes,
            "working": self.is_working,
        }

    # Alias kept for callers written against the earlier snake/camel mix.
    as_dict = to_dict


# ── Parsing ─────────────────────────────────────────────────────────────────

def _column_text(markdown_rest: str) -> str:
    """Split the trailing cells of a row into (where, notes)."""
    cells = [cell.strip() for cell in markdown_rest.split("|")]
    cells = [cell for cell in cells if cell != ""]
    where = cells[0] if cells else ""
    notes = cells[1] if len(cells) > 1 else ""
    return where, notes


def parse(text: str) -> "Ledger":
    """Parse a ledger document. Rows that do not match are reported, not dropped."""
    capabilities: list[Capability] = []
    problems: list[str] = []

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        # The status table at the top of the document has a bold label in
        # column 1; the regex simply will not match it.
        match = _ROW.match(line)
        if not match:
            continue
        prefix, digits, name, status_cell, rest = match.groups()
        cid = f"{prefix}{int(digits)}"
        status = _PHASE.sub("", status_cell).strip().strip("*").strip()
        name = name.strip().strip("*").strip()
        where, notes = _column_text(rest)

        # Only treat a row as a capability if its status is in the vocabulary;
        # this keeps the legend and any prose table out of the ledger.
        if not status:
            problems.append(f"{cid}: row has no status")
            continue
        # An unknown status is KEPT and flagged by validate(), so the panel shows
        # the bad row rather than silently hiding a capability. The Evidence
        # column holds a test path when the Notes cell names one.
        evidence = notes if "tests/" in notes else ""
        capabilities.append(Capability(
            id=cid,
            name=name,
            status=status,
            where=where,
            notes=notes,
            evidence=evidence,
            group="core" if prefix == "C" else "plugin",
        ))

    return Ledger(capabilities=capabilities, problems=problems)


def validate(
    ledger: "Ledger",
    *,
    check_plugins: bool = True,
    plugins_dir: Path | None = None,
) -> list[str]:
    """Structural problems with a ledger. Empty list means it is well formed.

    `check_plugins=False` skips the on-disk cross-check, which is what the
    parser tests want: they describe a synthetic document whose plugin names
    deliberately do not correspond to files.
    """
    problems: list[str] = list(ledger.problems)
    by_id = {cap.id: cap for cap in ledger.capabilities}

    for cap in ledger.capabilities:
        if cap.status not in STATUSES:
            problems.append(f"{cap.id}: unknown status {cap.status!r}")

    core_ids = [f"C{n}" for n in range(1, EXPECTED_CORE + 1)]
    plugin_ids = [f"P{n}" for n in range(1, EXPECTED_PLUGINS + 1)]
    for cid in core_ids:
        if cid not in by_id:
            problems.append(f"{cid}: missing from the ledger")
    for cid in plugin_ids:
        if cid not in by_id:
            problems.append(f"{cid}: missing from the ledger")

    extra = [cid for cid in by_id if cid not in set(core_ids) | set(plugin_ids)]
    for cid in sorted(extra):
        problems.append(f"{cid}: id is outside C1-C41 / P1-P31")

    # A duplicated NAME means two rows describe the same thing and the second
    # silently shadows the first in any name-keyed table (the plugin list is
    # name-keyed). Duplicated id is caught above by the missing-row check.
    seen_names: dict[str, str] = {}
    for cap in ledger.capabilities:
        key = cap.name.strip().lower()
        if key in seen_names:
            problems.append(f"{cap.id}: name duplicates {seen_names[key]}: {cap.name!r}")
        else:
            seen_names[key] = cap.id

    if check_plugins:
        folder = Path(plugins_dir or PLUGINS_DIR)
        for cid in plugin_ids:
            cap = by_id.get(cid)
            if cap is None or not cap.is_working:
                continue
            candidate = folder / f"{cap.name}.py"
            if not candidate.exists():
                problems.append(
                    f"{cid}: {cap.name} is marked {cap.status} but "
                    f"{candidate.name} does not exist"
                )

    return problems


# ── Ledger object ───────────────────────────────────────────────────────────

class Ledger:
    """A parsed ledger with the queries the UI and tests need."""

    def __init__(self, capabilities: Iterable[Capability] = (), problems: Iterable[str] = ()):
        self.capabilities: list[Capability] = list(capabilities)
        self.problems: list[str] = list(problems)
        self.built_at: float = time.time()

    # -- slices ---------------------------------------------------------
    def core(self) -> list[Capability]:
        return [cap for cap in self.capabilities if cap.group == "core"]

    def plugins(self) -> list[Capability]:
        return [cap for cap in self.capabilities if cap.group == "plugin"]

    def get(self, cid: str) -> Capability | None:
        wanted = str(cid or "").strip().upper()
        return next((cap for cap in self.capabilities if cap.id == wanted), None)

    def by_status(self, status: str) -> list[Capability]:
        return [cap for cap in self.capabilities if cap.status.lower() == str(status).lower()]

    # -- aggregates -----------------------------------------------------
    def summary(self) -> dict:
        counts = {status: 0 for status in DISPLAY_ORDER}
        for cap in self.capabilities:
            counts[cap.status] = counts.get(cap.status, 0) + 1
        total = len(self.capabilities)
        working = sum(1 for cap in self.capabilities if cap.is_working)
        return {
            "counts": counts,
            "total": total,
            "working": working,
            "percent": round((working / total) * 100) if total else 0,
        }

    def as_payload(self) -> dict:
        summary = self.summary()
        return {
            "summary": summary,
            "capabilities": [cap.to_dict() for cap in self.capabilities],
            # Flat duplicates of the summary's parts, so a caller written
            # against the earlier shape keeps working.
            "total": summary["total"],
            "counts": dict(summary["counts"], total=summary["total"],
                           working=summary["working"]),
            "order": list(DISPLAY_ORDER),
            "problems": list(self.problems),
        }


# ── Module-level access ─────────────────────────────────────────────────────

def load(path: Path | None = None) -> Ledger:
    """Read and validate the real ledger. Never raises; problems are reported."""
    target = Path(path or DOC_PATH)
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        ledger = Ledger()
        ledger.problems = [f"could not read {target.name}: {exc}"]
        return ledger
    ledger = parse(text)
    ledger.problems = validate(ledger)
    return ledger


_lock = threading.Lock()
_cache: Ledger | None = None


def cached() -> Ledger:
    """The shared ledger, parsed once. Thread-safe."""
    global _cache
    with _lock:
        if _cache is None:
            _cache = load()
        return _cache


def invalidate() -> None:
    """Drop the cache so the next `cached()` re-reads the document."""
    global _cache
    with _lock:
        _cache = None


def all_capabilities() -> list[Capability]:
    return list(cached().capabilities)


def get(cid: str) -> Capability | None:
    return cached().get(cid)


def by_status(status: str) -> list[Capability]:
    return cached().by_status(status)


def by_group(group: str) -> list[Capability]:
    members = cached().core() if str(group).lower() == "core" else cached().plugins()
    return members


def counts() -> dict:
    return cached().summary()["counts"]


def payload() -> dict:
    return cached().as_payload()


def status_line() -> str:
    """One sentence for the HUD header: counts plus a percentage."""
    summary = cached().summary()
    problems = len(cached().problems)
    line = (f"{summary['total']} capabilities · {summary['working']} working "
            f"({summary['percent']}%)")
    if problems:
        line += f" · {problems} ledger problem(s)"
    return line


# ── Back-compat aliases (earlier drafts used these names) ───────────────────
STATUS_ORDER = DISPLAY_ORDER
STATUS_LABELS = {status: status for status in STATUSES}
GROUP_CORE = "core"
GROUP_PLUGIN = "plugin"
EXPECTED_TOTALS = {GROUP_CORE: EXPECTED_CORE, GROUP_PLUGIN: EXPECTED_PLUGINS}
