"""
battery_report — battery state via psutil.

psutil.sensors_battery() covers Windows, macOS and Linux. On machines without
a battery (desktops) it returns None — the tool must say so, not crash.

Structure: `_read_battery()` is the only place that touches the sensor; the
`_*` helpers are pure functions over its result, so formatting can be
unit-tested without a battery present (feed them a fake object). The public
`battery_report()` is then just fetch → format.
"""
from __future__ import annotations

from typing import Any

import psutil

# Thresholds that decide the advice lines. Named so tuning them is a one-place
# change and the numbers are self-documenting at the call site.
_FULL_PCT = 95          # plugged in at/above this → "effectively full"
_LOW_PCT = 20           # unplugged at/below this → suggest plugging in
_MAX_RUNTIME_SECS = 24 * 3600   # ignore psutil's unknown/unlimited sentinels


def _read_battery() -> Any:
    """Return the psutil battery object, or None if the machine has none.

    Never raises: platforms without the sensor API land in the except and are
    handled by the caller exactly like a desktop without a battery.
    """
    try:
        return psutil.sensors_battery()
    except Exception:
        return None


def _runtime_clause(secsleft: Any, plugged: bool) -> str:
    """Estimated-runtime sentence, or '' when the OS did not give a sane one.

    psutil returns POWER_TIME_UNLIMITED / POWER_TIME_UNKNOWN sentinels in some
    cases — they arrive as huge or negative ints, so the range check filters
    them without needing to import the constants.
    """
    if plugged or not isinstance(secsleft, int) or not 0 < secsleft < _MAX_RUNTIME_SECS:
        return ""
    hours, rem = divmod(secsleft, 3600)
    return f" Roughly {hours}h {rem // 60:02d}m left."


def _advice_clause(pct: float, plugged: bool) -> str:
    """One actionable suggestion based on charge state, or ''."""
    if plugged and pct >= _FULL_PCT:
        return " You can unplug — it's effectively full."
    if not plugged and pct <= _LOW_PCT:
        return " Consider plugging in soon."
    return ""


def battery_report(parameters: dict, player=None, **_kw) -> str:
    batt = _read_battery()
    if batt is None:
        return "No battery detected — this machine runs on mains power."

    pct = float(batt.percent)
    plugged = bool(batt.power_plugged)
    state = "charging" if plugged else "on battery"

    line = f"Battery at {pct:.0f}%, {state}."
    line += _runtime_clause(getattr(batt, "secsleft", None), plugged)
    line += _advice_clause(pct, plugged)
    return line
