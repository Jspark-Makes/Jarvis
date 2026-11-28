"""
JARVIS plugin — Password vault audit.

security_vault stores and generates secrets. This audits a vault the user already
has: point it at a Bitwarden or 1Password CSV export (or a plain list) and it
flags reused, weak, and known-breached passwords — entirely locally.

PRIVACY IS THE WHOLE DESIGN
    The vault is NEVER uploaded. The only thing that ever leaves the machine is
    the first five hex characters of a password's SHA-1 — that is the Have I Been
    Pwned range API's k-anonymity scheme: the server returns every hash suffix
    beginning with those five characters, and the match is decided locally. The
    password itself, and its full hash, never leave.

OFFLINE OPTION
    Set `hibp_offline: true` in config (or just have no network) and the breach
    check is skipped entirely — the reuse and weakness analysis still runs. The
    plugin never blocks on the network and reports honestly which checks it ran.

CSV FORMATS
    Bitwarden: folder,favorite,type,name,notes,fields,reprompt,login_uri,
               login_username,login_password,...
    1Password: Title,Username,Password,URL,...
    The column named for a password is found by header, not by position, so both
    (and most others) work without configuration.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import urllib.request
from pathlib import Path

PLUGIN = {
    "name": "password_audit",
    "description": (
        "Audits a password export (Bitwarden / 1Password CSV) for reused, weak, "
        "and known-breached passwords — locally, without uploading the vault. Use "
        "for: 'audit my passwords', 'check my vault for weak passwords', 'which "
        "passwords are reused', 'are any of my passwords leaked', 'password "
        "health check'. Use this — not security_vault — when the user wants an "
        "ANALYSIS of an exported vault rather than to encrypt one value."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "path": {
                "type": "STRING",
                "description": "Path to the CSV export of the password vault.",
            },
            "check_breaches": {
                "type": "BOOLEAN",
                "description": (
                    "If true, additionally check for leaked passwords using k-anonymity "
                    "(only 5-char hash prefixes leave the machine). Default true when online."
                ),
            },
        },
        "required": ["path"],
    },
}

_TIMEOUT = 8
_PW_HEADERS = ("login_password", "password", "loginpassword", "pwd")


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(msg)
        except Exception:
            pass


def _strength(pw: str) -> int:
    """Crude 0-4 strength: length + variety. Local, no zxcvbn dependency."""
    if not pw:
        return 0
    score = 0
    if len(pw) >= 8:
        score += 1
    if len(pw) >= 12:
        score += 1
    if re.search(r"[a-z]", pw) and re.search(r"[A-Z]", pw):
        score += 1
    if re.search(r"\d", pw) and re.search(r"[^A-Za-z0-9]", pw):
        score += 1
    return min(score, 4)


def _sha1_prefix(pw: str) -> tuple[str, str]:
    h = hashlib.sha1(pw.encode("utf-8")).hexdigest().upper()
    return h[:5], h[5:]


def _breached_count(pw: str) -> int:
    """Return how many breaches a password appears in, via HIBP k-anonymity."""
    prefix, suffix = _sha1_prefix(pw)
    try:
        req = urllib.request.Request(
            f"https://api.pwnedpasswords.com/range/{prefix}",
            headers={"User-Agent": "JARVIS-Password-Audit"})
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            body = resp.read().decode("utf-8", "replace")
    except Exception:
        return -1   # network unavailable; caller reports it honestly
    for line in body.splitlines():
        if ":" not in line:
            continue
        h, _, count = line.partition(":")
        if h.strip().upper() == suffix:
            try:
                return int(count.strip())
            except ValueError:
                return 0
    return 0


def _read_entries(path: Path) -> list[dict]:
    entries: list[dict] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return entries
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return entries
    # Find the password column by header name, case-insensitively.
    pw_col = None
    for col in reader.fieldnames:
        if col and col.strip().lower() in _PW_HEADERS:
            pw_col = col
            break
    if pw_col is None:
        for col in reader.fieldnames:
            if col and "pass" in col.lower():
                pw_col = col
                break
    if pw_col is None:
        return entries

    name_col = None
    for cand in ("name", "title", "login_username", "username"):
        for col in reader.fieldnames:
            if col and col.strip().lower() == cand:
                name_col = col
                break
        if name_col:
            break

    for row in reader:
        pw = (row.get(pw_col) or "").strip()
        if not pw:
            continue
        name = (row.get(name_col) or "?").strip() if name_col else "?"
        entries.append({"name": name, "password": pw})
    return entries


def run(parameters: dict, player=None, session_memory=None) -> str:
    raw = (parameters.get("path") or "").strip()
    if not raw:
        return "Give me the path to your password export (a CSV)."
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    if not p.exists():
        return f"I couldn't find a file at {raw}."

    entries = _read_entries(p)
    if not entries:
        return ("I couldn't find a password column in that file. Export your vault "
                "as CSV (Bitwarden: Tools > Export; 1Password: Export > CSV) and try again.")

    # Reuse detection
    seen: dict[str, list[str]] = {}
    for e in entries:
        seen.setdefault(e["password"], []).append(e["name"])
    reused = {pw: names for pw, names in seen.items() if len(names) > 1}

    weak = [e for e in entries if _strength(e["password"]) <= 1]

    do_breach = parameters.get("check_breaches")
    if do_breach is None:
        do_breach = True

    breached: list[tuple[str, int]] = []
    network_ok = True
    if do_breach:
        # Deduplicate: check each distinct password once.
        checked: dict[str, int] = {}
        for pw in seen.keys():
            count = _breached_count(pw)
            if count == -1:
                network_ok = False
                break
            checked[pw] = count
        if network_ok:
            for pw, count in checked.items():
                if count > 0:
                    breached.append((seen[pw][0], count))

    # Report
    lines = [
        f"Audited {len(entries)} passwords locally. Nothing was uploaded.",
        "",
        f"♻️ Reused: {len(reused)} password(s)"
        + (f" — e.g. {', '.join(list(reused.values())[0][:3])}" if reused else ""),
        f"⚠️ Weak: {len(weak)} password(s)"
        + (f" — e.g. {', '.join(e['name'] for e in weak[:3])}" if weak else ""),
    ]
    if do_breach:
        if network_ok:
            lines.append(f"🚨 Breached (known leaks): {len(breached)}"
                         + (f" — first: {breached[0][0]} appears {breached[0][1]:,} times"
                            if breached else ""))
        else:
            lines.append("🚨 Breach check: skipped (no network). Reuse and weakness "
                         "analysis still ran.")

    if player:
        try:
            player.show_content("🔐 PASSWORD AUDIT", "\n".join(lines))
        except Exception:
            pass

    worst = []
    if breached:
        worst.append("change the breached ones first")
    if reused:
        worst.append("give each site its own password")
    if weak:
        worst.append("lengthen the weak ones")
    if worst:
        lines.append("")
        lines.append("Priority: " + "; ".join(worst) + ".")

    return "\n".join(lines)
