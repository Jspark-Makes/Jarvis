"""Template for the deterministically-planned file-organising step.

WHY THIS IS A FILE AND NOT AN f-STRING IN agent.py

    It is generated source: the loop writes it into a subprocess and the critic
    reads its output. As an f-string it needed every brace doubled and every
    regex backslash escaped twice, which is exactly the kind of quoting that
    hides bugs — the first version emitted a SyntaxError into the subprocess.
    Here the only substitutions are named tokens replaced with repr()/int(), and the
    result is checked by compiling it before it is ever run (see
    agent._fallback_script).

CONTRACT WITH THE AGENT

    ROOT    absolute source folder (inside the sandbox)
    DEST    absolute destination folder (inside the sandbox)
    EXT     a single lowercase suffix like ".pdf", or None for every file
    RENAME  prefix each name with the file's date, YYYY-MM-DD-name
    MOVE    move into DEST

    DRY RUN BY DEFAULT. Nothing on disk changes unless the environment variable
    JARVIS_GO is "1". That is deliberate: the same script is what the plan
    previews, so a bug in the plan shows up as printed intent, not as renamed
    files. The agent's executor sets JARVIS_GO only for an approved step.
"""

import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(r"%(root)s")
DEST = Path(r"%(dest)s")
EXT = %(ext)s
# FILTER is a regex over the FILE NAME, for requests like "only the ones whose
# name mentions a year". The substituted expression evaluates to None (no filter)
# or to a quoted pattern; the comparison is against None itself, not against the
# four-letter string "None", which would have compiled the text "None" and
# matched nothing.
FILTER_PATTERN = %(filter)s
FILTER = re.compile(FILTER_PATTERN) if FILTER_PATTERN else None
RENAME = %(rename)s
MOVE = %(move)s
DO_IT = os.environ.get("JARVIS_GO") == "1"

MONTHS = {m.lower(): i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}

# A date in the filename is better evidence than the mtime, which changes when a
# file is downloaded or copied. Both forms below are unambiguous; anything else
# falls back to mtime rather than guessing a day.
_DATE_ISO = re.compile(r"(20\d{2})[-_ .]?(\d{2})[-_ .]?(\d{2})")
_DATE_TEXT = re.compile(r"(\d{1,2})[-_ .]([A-Za-z]{3})[A-Za-z]*[-_ .](20\d{2})")


def guess_date(p: Path) -> datetime:
    m = _DATE_ISO.search(p.name)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    m = _DATE_TEXT.search(p.name)
    if m and m.group(2).lower() in MONTHS:
        try:
            return datetime(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
        except ValueError:
            pass
    return datetime.fromtimestamp(p.stat().st_mtime)


def tidy_stem(name: str) -> str:
    """The filename without its date, so a rename does not repeat the date."""
    stem = _DATE_ISO.sub(" ", name)
    stem = _DATE_TEXT.sub(" ", stem)
    stem = re.sub(r"[-_ ]{2,}", " ", stem).strip(" -_")
    stem = re.sub(r"[^\w\- ]", "", stem)[:40].strip()
    return stem or "file"


def safe_target(target: Path) -> Path:
    """Never overwrite: `name.pdf` becomes `name (1234).pdf` when taken."""
    if not target.exists():
        return target
    return target.with_name(f"{target.stem} ({target.stat().st_size}){target.suffix}")


def main() -> int:
    if not ROOT.is_dir():
        print("Source folder does not exist: " + str(ROOT))
        return 2

    files = [p for p in sorted(ROOT.rglob("*"))
             if p.is_file()
             and (EXT is None or p.suffix.lower() == EXT)
             and (FILTER is None or FILTER.search(p.name))
             and DEST not in p.parents]
    print(f"{len(files)} candidate file(s) under {ROOT}")
    if not files:
        return 0

    if MOVE and DO_IT:
        DEST.mkdir(parents=True, exist_ok=True)

    done = skipped = 0
    for p in files:
        when = guess_date(p)
        target = p
        if RENAME:
            target = p.with_name(f"{when.strftime('%%Y-%%m-%%d')}-{tidy_stem(p.stem)}{p.suffix.lower()}")
        if MOVE:
            target = DEST / target.name
        target = safe_target(target)
        print(("MOVE " if MOVE else "RENAME ") + p.name + " -> " + target.name)
        if DO_IT:
            try:
                if MOVE:
                    shutil.move(str(p), str(target))
                elif RENAME and target != p:
                    p.rename(target)
                done += 1
            except OSError as exc:
                print("  skipped: " + str(exc))
                skipped += 1
        else:
            done += 1
    verb = "Applied" if DO_IT else "Would apply"
    print(f"{verb}: {done} file(s)" + (f", {skipped} skipped" if skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
