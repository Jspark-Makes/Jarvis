import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Point the stores at a scratch directory so the test never touches real memory.
scratch = Path(tempfile.mkdtemp(prefix="jarvis_consolidate_"))
import core.mind.consolidation as cons
cons.DAILY_PATH = scratch / "daily.json"
cons.DURABLE_PATH = scratch / "durable.json"

from core.mind.journal import Thought

DAY = 86400.0
now = time.time()

def entry(days_ago, content):
    return Thought("t", now - days_ago * DAY - 60, "observe", content, {})

# A theme that recurs on 4 distinct days should be promoted.
# A theme on 2 days should NOT be: that is one busy afternoon, not a pattern.
entries = []
for d in (5, 4, 3, 2):
    entries += [entry(d, "keynote roadshow planning session"),
                entry(d, "keynote roadshow planning review"),
                entry(d, "keynote roadshow rehearsal notes")]
for d in (4, 3):
    entries += [entry(d, "focaccia baking experiment"),
                entry(d, "focaccia baking results")]

cons.journal.tail = lambda n=5000: entries

print("=== consolidation pass ===")
report = cons.consolidate(now=now)
print(" ", report)

daily = cons.load_daily()
durable = cons.load_durable()

print()
print("=== daily summaries ===")
for day in sorted(daily):
    print(f"  {day}  entries={daily[day]['entries']:2}  themes={daily[day]['themes'][:4]}")

print()
print("=== durable memory (promotion threshold = %d distinct days) ===" % cons.PROMOTION_THRESHOLD)
for key, fact in durable.items():
    print(f"  {key:12} days_seen={len(fact['days_seen'])}  active={fact['active']}")

print()
problems = []
if "keynote" not in durable:
    problems.append("recurring theme 'keynote' was NOT promoted (should be)")
if "focaccia" in durable:
    problems.append("theme 'focaccia' WAS promoted but only appeared on 2 days")
for key, fact in durable.items():
    if len(fact["days_seen"]) < cons.PROMOTION_THRESHOLD:
        problems.append(f"{key} promoted below threshold")

print("=== decay check ===")
stale = scratch / "durable_stale.json"
cons.DURABLE_PATH = stale
stale.write_text(json.dumps({
    "old_fact": {"text": "something from long ago", "days_seen": ["2020-01-01"],
                 "first_seen": 0, "last_seen": now - 90 * DAY,
                 "reinforcements": 3, "active": True}
}), encoding="utf-8")
cons.consolidate(now=now)
decayed = cons.load_durable()
if "old_fact" in decayed:
    state = decayed["old_fact"]["active"]
    print(f"  old_fact active={state}  (demoted, still present: {'ok' if not state else 'FAILED'})")
    if state:
        problems.append("stale fact was not demoted")
else:
    problems.append("stale fact was DELETED instead of demoted")

print()
print("=== HUD timeline ===")
cons.DURABLE_PATH = scratch / "durable.json"
board = cons.timeline()
print("  counts:", board["counts"])
print("  long_term entries:", len(board["long_term"]))
for row in board["long_term"][:3]:
    print("   -", row["text"][:64], f"(days={row['days']})")

print()
print("PROBLEMS:", problems if problems else "none")
