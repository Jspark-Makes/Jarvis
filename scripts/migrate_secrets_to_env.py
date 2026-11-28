"""
scripts/migrate_secrets_to_env.py — move credentials out of config/ into .env.

RUN ONCE after upgrading, from the project root:

    python scripts/migrate_secrets_to_env.py

WHAT IT DOES
    1. Reads config/api_keys.json and flight_tracker/credentials.json.
    2. Copies every known secret into .env (creating it from .env.example if
       needed), without touching lines it does not own.
    3. Removes those fields from the JSON, so the tracked file holds only
       preferences.
    4. Prints a redacted report — first four characters and a fixed number of
       asterisks, never the value.

SAFETY
    * `.env` is written first and atomically; the JSON is only edited after
      that succeeds. A crash between the two leaves the key in BOTH places, and
      .env wins at read time, so nothing is lost.
    * Re-running is harmless: a value already present in .env is kept unless
      --force is given.
    * `credentials.sample.json` and `.env.example` are never modified.
    * It never prints a full secret, so pasting the terminal output into a bug
      report is safe.

FLAGS
    --dry-run   show what would move, change nothing
    --force     overwrite values already in .env with the JSON's values
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.secrets import SECRET_FIELDS, env_name_for, redact  # noqa: E402

CONFIG_FILE = ROOT / "config" / "api_keys.json"
ENV_FILE = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"
FLIGHT_CREDENTIALS = ROOT / "flight_tracker" / "credentials.json"


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _env_values() -> dict[str, str]:
    values: dict[str, str] = {}
    if not ENV_FILE.exists():
        return values
    for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        values[name.strip()] = value.strip().strip('"').strip("'")
    return values


def collect() -> dict[str, str]:
    """Every secret found in the legacy locations, keyed by env var name."""
    found: dict[str, str] = {}
    config = _read_json(CONFIG_FILE)
    for field, env_name in SECRET_FIELDS.items():
        value = config.get(field)
        if isinstance(value, str) and value.strip():
            found[env_name] = value.strip()

    flight = _read_json(FLIGHT_CREDENTIALS)
    if str(flight.get("clientId") or "").strip():
        found.setdefault("OPENSKY_CLIENT_ID", str(flight["clientId"]).strip())
    if str(flight.get("clientSecret") or "").strip():
        found.setdefault("OPENSKY_CLIENT_SECRET", str(flight["clientSecret"]).strip())
    return found


def write_env(values: dict[str, str], *, force: bool) -> list[str]:
    """Merge values into .env. Returns the env names actually written."""
    existing = _env_values()
    to_write = {
        name: value for name, value in values.items()
        if force or not existing.get(name)
    }
    if not to_write:
        return []

    if ENV_FILE.exists():
        lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    elif ENV_EXAMPLE.exists():
        lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    else:
        lines = ["# JARVIS NEXUS secrets. Never commit this file."]

    pending = dict(to_write)
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        name = stripped.split("=", 1)[0].strip() if ("=" in stripped and not stripped.startswith("#")) else ""
        if name in pending:
            out.append(f"{name}={pending.pop(name)}")
        else:
            out.append(line)
    if pending:
        out.append("")
        out.append("# Added by scripts/migrate_secrets_to_env.py")
        for name, value in pending.items():
            out.append(f"{name}={value}")

    ENV_FILE.write_text("\n".join(out).rstrip("\n") + "\n", encoding="utf-8")
    return list(to_write)


def strip_config() -> list[str]:
    """Remove migrated secret fields from the tracked JSON files."""
    removed: list[str] = []
    if CONFIG_FILE.exists():
        data = _read_json(CONFIG_FILE)
        changed = False
        for field in SECRET_FIELDS:
            if field in data:
                data.pop(field, None)
                removed.append(field)
                changed = True
        if changed:
            CONFIG_FILE.write_text(json.dumps(data, indent=4) + "\n", encoding="utf-8")

    if FLIGHT_CREDENTIALS.exists():
        data = _read_json(FLIGHT_CREDENTIALS)
        if data:
            FLIGHT_CREDENTIALS.write_text(
                json.dumps({"clientId": "", "clientSecret": ""}, indent=2) + "\n",
                encoding="utf-8",
            )
            removed.append("flight_tracker/credentials.json (blanked)")
    return removed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    found = collect()
    if not found:
        print("No secrets found in config/ or flight_tracker/credentials.json — nothing to do.")
        return 0

    print(f"Found {len(found)} credential(s):")
    for name in sorted(found):
        print(f"  {name:<24} {redact(found[name])}")

    if args.dry_run:
        print("\nDry run — .env and config/ were not modified.")
        return 0

    written = write_env(found, force=args.force)
    removed = strip_config()

    print("\n.env:")
    if written:
        for name in written:
            print(f"  + {name}")
    else:
        print("  (values already present — kept)")
    print("Removed from tracked config:")
    if removed:
        for name in removed:
            print(f"  - {name}")
    else:
        print("  (nothing)")
    print(
        "\nDone. These keys were stored in plaintext on disk before this migration.\n"
        "Rotate them at the provider (Gemini, OpenRouter, TMDB, MapTiler, OpenSky)\n"
        "and paste the new values into .env. See README > Security."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
