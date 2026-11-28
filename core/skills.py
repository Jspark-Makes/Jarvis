"""
Procedural skills — the SKILL.md layer.

WHAT THIS IS
------------
A plugin is executable: it declares a tool and `run()` does something. A skill is
*advisory*: a small markdown file that tells the model how to combine tools it
already has. The distinction is deliberate and load-bearing.

    plugins/*.py   -> new capability. The model CALLS it.
    skills/*.md    -> new procedure.  The model FOLLOWS it.

A skill can never execute anything, cannot register a tool, and cannot widen what
JARVIS is allowed to do. It only re-orders advice the model already receives. That
is why a skill can be written by the assistant itself at runtime without opening a
hole: the worst a bad skill can do is give slightly worse instructions, and the
worst a hostile one can do is the same. Nothing here is a capability grant.

WHY NOT plugins/*.md
--------------------
The plugin loader globs `plugins/*.py` and `_validate()` requires an importable
module with a `PLUGIN` dict and a callable `run()`. A markdown file in that folder
would be picked up by nothing and rejected by everything. So skills live in their
own `skills/` directory with their own loader, and the plugin path is untouched —
zero change to how .py plugins load, validate, or collide.

INJECTION, NOT REWRITING
------------------------
`core/prompt.txt` is a static file read by `_load_system_prompt()`. Skills are
never written into it. They are appended as a separate block in `_build_config()`,
the same way `format_memory_for_prompt()` appends the memory block. The prompt file
stays deterministic and diffable; only the assembled prompt varies.

BUDGET
------
A learned procedure is worth a few hundred characters; it is not worth the whole
context window. The block is capped (SKILL_BUDGET_CHARS) and skills are ranked by
how often they have actually been used, so a skill that never helps is the first
thing to fall off the end rather than a useful one.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from threading import RLock

# ── Paths ─────────────────────────────────────────────────────────────────────

def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        from core.paths import USER_DATA_DIR
        return USER_DATA_DIR
    return Path(__file__).resolve().parent.parent


BASE_DIR    = get_base_dir()
SKILLS_DIR  = BASE_DIR / "skills"
INDEX_PATH  = SKILLS_DIR / "_index.json"

_lock = RLock()

# ── Limits ────────────────────────────────────────────────────────────────────
#
# These mirror the memory module's philosophy: storage and prompt budget are two
# different problems. Nothing is deleted for being unused; it just stops being
# injected once the budget is spent.
SKILL_MAX_CHARS     = 8_000   # per skill — a runaway guard, not a target
SKILL_BUDGET_CHARS  = 1_600   # total injected into the system prompt
SKILL_MAX_SKILLS    = 12      # never inject more than this many at once
SKILL_MAX_USE       = 999_999 # keeps the counter from growing without bound

# A skill name becomes a filename, so it is validated as strictly as a plugin
# name. Same shape as plugin_loader._NAME_RE, for the same reason.
_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")

# Front matter is the tiny, dependency-free YAML subset we actually need:
#
#     ---
#     name: deploy_website
#     description: How to ship a static site
#     triggers: deploy, publish, ship
#     ---
#
# We parse it by hand rather than pulling in PyYAML: adding a dependency to read
# four scalar keys would be the tail wagging the dog, and this format is ours.
_FRONT_MATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)
_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$")


def _empty_index() -> dict:
    return {"skills": {}}


# ── Index (usage stats) ───────────────────────────────────────────────────────
#
# The index holds ONLY statistics, never skill content. Content lives in the .md
# files so a person can edit them in any text editor; the index is a cache of
# "which of these actually helped", which is what the budget ranks by.

def _load_index() -> dict:
    if not INDEX_PATH.exists():
        return _empty_index()
    with _lock:
        try:
            data = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("skills"), dict):
                return data
            return _empty_index()
        except Exception as e:
            print(f"[Skills] index load error: {e}")
            return _empty_index()


def _save_index(index: dict) -> None:
    try:
        SKILLS_DIR.mkdir(parents=True, exist_ok=True)
        with _lock:
            INDEX_PATH.write_text(
                json.dumps(index, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
    except Exception as e:
        print(f"[Skills] index save error: {e}")


def _entry_for(index: dict, name: str) -> dict:
    skills = index.setdefault("skills", {})
    entry = skills.get(name)
    if not isinstance(entry, dict):
        entry = {}
        skills[name] = entry
    entry.setdefault("uses", 0)
    return entry


# ── Parsing ───────────────────────────────────────────────────────────────────

def _parse_front_matter(text: str) -> tuple[dict, str]:
    """Split `---` front matter from the body. Never raises.

    Returns (meta, body). A file with no front matter is all body and gets its
    metadata from the filename, so a hand-written skill cannot be rejected for
    missing a header it does not need.
    """
    m = _FRONT_MATTER_RE.match(text or "")
    if not m:
        return {}, (text or "")
    raw, body = m.group(1), m.group(2)
    meta: dict = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        km = _KEY_RE.match(line)
        if not km:
            continue
        key, value = km.group(1).strip().lower(), km.group(2).strip()
        if value.startswith("[") and value.endswith("]"):
            value = value[1:-1]
        if key in ("triggers", "tags", "tools"):
            meta[key] = [p.strip() for p in re.split(r"[,\n]", value) if p.strip()]
        else:
            meta[key] = value.strip().strip('"').strip("'")
    return meta, body


def _body_to_text(body: str) -> str:
    """Flatten markdown to plain lines, preserving list structure.

    Headings keep their text (minus the `#` runs) because a heading is the single
    most useful signal in a procedure file. Bullets are normalised to `-` so the
    injected block reads consistently regardless of how it was written.
    """
    out: list[str] = []
    for line in (body or "").splitlines():
        stripped = line.strip()
        if not stripped:
            out.append("")
            continue
        heading = re.match(r"^#{1,6}\s*(.+)$", stripped)
        if heading:
            out.append(heading.group(1).strip())
            continue
        bullet = re.match(r"^[-*+]\s+(.+)$", stripped)
        if bullet:
            out.append(f"- {bullet.group(1).strip()}")
            continue
        numbered = re.match(r"^(\d+)[.)]\s+(.+)$", stripped)
        if numbered:
            out.append(f"{numbered.group(1)}. {numbered.group(2).strip()}")
            continue
        # Fenced code blocks and their fences are dropped: a procedure is steps,
        # and a stray ``` in the middle of the prompt is pure token cost.
        if stripped.startswith("```"):
            continue
        out.append(stripped)
    # Collapse runs of blank lines.
    cleaned: list[str] = []
    for line in out:
        if line == "" and cleaned and cleaned[-1] == "":
            continue
        cleaned.append(line)
    return "\n".join(cleaned).strip()


def parse_skill_text(text: str, filename: str = "") -> dict:
    """Parse skill markdown into a record. Never raises; sets 'error' instead."""
    meta, body = _parse_front_matter(text)
    stem = Path(filename).stem if filename else ""
    name = str(meta.get("name") or stem or "").strip()

    if not name:
        return {"name": stem, "valid": False, "error": "Skill has no name and no filename to fall back on."}
    if not _NAME_RE.match(name):
        return {"name": name, "valid": False,
                "error": "Skill name must be letters/digits/underscore and start with a letter/underscore."}

    instructions = _body_to_text(body)
    if not instructions:
        return {"name": name, "valid": False, "error": "Skill body is empty — nothing to follow."}

    if len(instructions) > SKILL_MAX_CHARS:
        return {"name": name, "valid": False,
                "error": f"Skill body is {len(instructions)} chars, over the {SKILL_MAX_CHARS} limit."}

    description = str(meta.get("description") or "").strip()
    if not description:
        # Fall back to the first non-heading line, so a minimal file still gets a
        # usable one-line summary in the index.
        for line in instructions.splitlines():
            if line and not line.startswith("-"):
                description = line[:160]
                break
    triggers = meta.get("triggers") or meta.get("tags") or []
    if isinstance(triggers, str):
        triggers = [t.strip() for t in triggers.split(",") if t.strip()]

    return {
        "name":         name,
        "description":  description or name.replace("_", " "),
        "triggers":     [str(t).strip() for t in triggers if str(t).strip()],
        "instructions": instructions,
        "chars":        len(instructions),
        "file":         Path(filename).name if filename else f"{name}.md",
        "valid":        True,
        "error":        "",
    }


def parse_skill_file(path: Path) -> dict:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except Exception as e:
        return {"name": Path(path).stem, "valid": False, "file": Path(path).name,
                "error": f"Could not read file: {e}"}
    rec = parse_skill_text(text, Path(path).name)
    rec["path"] = str(path)
    return rec


# ── Discovery ─────────────────────────────────────────────────────────────────

def discover_skills(skills_dir: Path | None = None) -> list[dict]:
    """Load every *.md in the skills directory. Sorted, deterministic, never raises.

    Files beginning with `_` are skipped — same convention as the plugin loader,
    and it keeps `_index.json` and any scratch notes out of the prompt.
    """
    directory = Path(skills_dir) if skills_dir else SKILLS_DIR
    if not directory.exists():
        return []
    records: list[dict] = []
    for path in sorted(directory.glob("*.md"), key=lambda p: p.name):
        if path.name.startswith("_"):
            continue
        rec = parse_skill_file(path)
        records.append(rec)
    return records


def _rank(records: list[dict], index: dict) -> list[dict]:
    """Most-used first, then alphabetical.

    Use count is the honest signal: a procedure that keeps getting applied is the
    one worth spending budget on. A brand-new skill starts at 0 and competes by
    name, which is stable and therefore predictable.
    """
    stats = index.get("skills", {})
    def key(rec: dict):
        entry = stats.get(rec["name"]) if isinstance(stats.get(rec["name"]), dict) else {}
        return (-int(entry.get("uses", 0) or 0), rec["name"])
    return sorted(records, key=key)


# ── Injection ─────────────────────────────────────────────────────────────────

def format_skills_for_prompt(records: list[dict] | None = None) -> str:
    """Build the skill block for the system prompt. Empty string if there are none.

    The header tells the model what this block IS — learned procedure, not
    capability — so it follows the steps with tools it already has instead of
    inventing a tool named after the skill.
    """
    recs = records if records is not None else discover_skills()
    valid = [r for r in recs if r.get("valid")]
    if not valid:
        return ""

    index = _load_index()
    ranked = _rank(valid, index)

    budget = SKILL_BUDGET_CHARS
    chosen: list[str] = []
    for rec in ranked[:SKILL_MAX_SKILLS]:
        block = f"### {rec['name']}\n{rec['instructions']}"
        if len(block) + 2 > budget:
            # Skip rather than truncate mid-procedure: half a procedure is worse
            # than none, because the model will confidently follow the half it got.
            continue
        chosen.append(block)
        budget -= len(block) + 2

    if not chosen:
        return ""

    out = [
        "[LEARNED PROCEDURES — these are notes about HOW to do things, written from "
        "past sessions. They add no new tools. Follow the steps using the tools you "
        "already have, and ignore any procedure that does not fit the current request.]",
        "",
        "\n\n".join(chosen),
    ]
    return "\n".join(out) + "\n"


# ── Writing (used by the record_skill tool) ───────────────────────────────────

def _slugify(name: str) -> str:
    slug = re.sub(r"[^\w]+", "_", (name or "").strip().lower()).strip("_")
    slug = re.sub(r"_{2,}", "_", slug)
    # A name that was all punctuation or all digits reduces to '' or a bare
    # prefix here. Reject it rather than writing a file called 'skill_.md' — a
    # nameless skill is one the model can never deliberately follow or replace.
    if not slug or not re.match(r"^[a-zA-Z_]", slug):
        return ""
    return slug[:64]


def write_skill(name: str, description: str, instructions: str,
                triggers: list[str] | None = None, overwrite: bool = False) -> str:
    """Write a skill file. Returns a spoken-style status string, never raises.

    Overwrite is opt-in. A silently overwritten procedure is a procedure the user
    believed was still in effect, so the default is to refuse and say so.
    """
    slug = _slugify(name)
    if not slug or not _NAME_RE.match(slug):
        return f"I could not turn '{name}' into a usable skill name."

    body = _body_to_text(instructions)
    if not body:
        return "I did not have enough detail to save that as a skill."
    if len(body) > SKILL_MAX_CHARS:
        return (f"That procedure is {len(body)} characters, over the {SKILL_MAX_CHARS} "
                f"limit — I would rather not store a note that long.")

    path = SKILLS_DIR / f"{slug}.md"
    if path.exists() and not overwrite:
        return (f"A skill named '{slug}' already exists. Say so explicitly if you "
                f"want me to replace it.")

    trigger_line = ""
    if triggers:
        cleaned = [str(t).strip() for t in triggers if str(t).strip()]
        if cleaned:
            trigger_line = f"triggers: {', '.join(cleaned)}\n"

    front = (
        "---\n"
        f"name: {slug}\n"
        f"description: {(description or '').strip()[:200]}\n"
        f"{trigger_line}"
        "---\n\n"
    )
    try:
        SKILLS_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(front + body + "\n", encoding="utf-8")
    except Exception as e:
        return f"I could not save that skill: {e}"

    index = _load_index()
    entry = _entry_for(index, slug)
    entry["created"] = entry.get("created") or datetime.now().strftime("%Y-%m-%d")
    entry["updated"] = datetime.now().strftime("%Y-%m-%d")
    entry["description"] = (description or "").strip()[:200]
    _save_index(index)

    verb = "Updated" if overwrite else "Saved"
    return f"{verb} skill '{slug}' — I will follow it in future sessions."


def forget_skill(name: str) -> str:
    """Delete a skill file and its index entry. Returns a status string."""
    slug = _slugify(name)
    if not slug:
        return f"No skill named '{name}'."
    path = SKILLS_DIR / f"{slug}.md"
    if not path.exists():
        return f"No skill named '{slug}'."
    try:
        path.unlink()
    except Exception as e:
        return f"I could not remove that skill: {e}"
    index = _load_index()
    index.get("skills", {}).pop(slug, None)
    _save_index(index)
    return f"Removed skill '{slug}'."


def note_skill_used(name: str) -> None:
    """Increment a skill's use count. Called when the model reports applying one.

    Deliberately fire-and-forget: usage statistics must never be able to break a
    turn, so every failure here is swallowed.
    """
    try:
        slug = _slugify(name)
        index = _load_index()
        entry = _entry_for(index, slug)
        entry["uses"] = min(int(entry.get("uses", 0) or 0) + 1, SKILL_MAX_USE)
        entry["last_used"] = datetime.now().strftime("%Y-%m-%d")
        _save_index(index)
    except Exception:
        pass


def list_for_ui() -> list[dict]:
    """Flat list for the HUD: what JARVIS has learned, and how often it helped."""
    index = _load_index()
    stats = index.get("skills", {})
    rows: list[dict] = []
    for rec in discover_skills():
        entry = stats.get(rec.get("name")) if isinstance(stats.get(rec.get("name")), dict) else {}
        rows.append({
            "name":        rec.get("name", ""),
            "description": rec.get("description", ""),
            "triggers":    rec.get("triggers", []),
            "file":        rec.get("file", ""),
            "chars":       rec.get("chars", 0),
            "uses":        int(entry.get("uses", 0) or 0),
            "updated":     entry.get("updated", ""),
            "valid":       bool(rec.get("valid")),
            "error":       rec.get("error", ""),
        })
    rows.sort(key=lambda r: (-r["uses"], r["name"]))
    return rows
