"""Move every API key into .env and report what is configured where.

Why a script and not a set of hand edits:
  * `.env` must never be half-written - a crash mid-write leaves the app with no
    key at all, so the file is written once, atomically.
  * Values are never printed. The report names each key's SOURCE and length only,
    which is enough to prove it landed without leaking it into a terminal,
    a log, or (as happened earlier) a chat transcript.
  * Legacy secret fields are removed from config/api_keys.json so there is exactly
    one copy. core/secrets.py reads .env first anyway; leaving a stale duplicate
    in the JSON is how the wrong key ends up "working" after a rotation.

Usage:
    python scripts/consolidate_api_keys.py            # dry run: report only
    python scripts/consolidate_api_keys.py --apply    # write .env, clean JSON
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import secrets  # noqa: E402

ENV_PATH = ROOT / ".env"
CONFIG_PATH = ROOT / "config" / "api_keys.json"

# Config key -> the env var the app reads (single source: core/secrets.py).
FIELDS: dict[str, str] = dict(secrets.SECRET_FIELDS)

# Keys that are optional integrations and need a service, not just a value.
OPTIONAL = {
    "telegram_bot_token", "home_assistant_token",
    "json2video_api_key", "opensky_client_id", "opensky_client_secret",
}


def read_env_lines() -> list[str]:
    if not ENV_PATH.exists():
        return []
    return ENV_PATH.read_text(encoding="utf-8").splitlines()


def env_values(lines: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        out[name.strip()] = value.strip().strip('"').strip("'")
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="write the files")
    args = parser.parse_args()

    lines = read_env_lines()
    existing = env_values(lines)
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        config = {}

    resolved: dict[str, tuple[str, str]] = {}
    for field, env_name in FIELDS.items():
        if existing.get(env_name):
            resolved[field] = ("dotenv", existing[env_name])
            continue
        if os.environ.get(env_name, "").strip():
            resolved[field] = ("environment", os.environ[env_name].strip())
            continue
        legacy = config.get(field)
        if isinstance(legacy, str) and legacy.strip():
            resolved[field] = ("config/api_keys.json", legacy.strip())
            continue
        if field.startswith("opensky_"):
            try:
                cred = json.loads((ROOT / "flight_tracker" / "credentials.json")
                                  .read_text(encoding="utf-8"))
                key = "clientId" if field == "opensky_client_id" else "clientSecret"
                if str(cred.get(key) or "").strip():
                    resolved[field] = ("flight_tracker/credentials.json", cred[key].strip())
                    continue
            except Exception:
                pass
        resolved[field] = ("", "")

    print("Current sources (values never shown)\n")
    print(f"  {'config key':24} {'env var':22} {'source':32} value")
    print("  " + "-" * 92)
    for field, env_name in FIELDS.items():
        source, value = resolved[field]
        shown = f"{len(value)} chars" if value else "-"
        print(f"  {field:24} {env_name:22} {source or 'MISSING':32} {shown}")

    move = {f: v for f, (s, v) in resolved.items()
            if v and s in ("config/api_keys.json", "flight_tracker/credentials.json")}
    missing_required = [f for f in ("gemini_api_key",) if not resolved[f][1]]
    missing_optional = [f for f in OPTIONAL if not resolved[f][1]]

    print(f"\n  already in .env : {sum(1 for s, v in resolved.values() if v and s != 'config/api_keys.json')}")
    print(f"  to migrate      : {len(move)}  ({', '.join(move) or 'none'})")
    print(f"  optional & unset: {len(missing_optional)}  ({', '.join(missing_optional) or 'none'})")
    if missing_required:
        print(f"  !! REQUIRED MISSING: {', '.join(missing_required)} - the app will not start")

    if not args.apply:
        print("\n  dry run - re-run with --apply to write .env and clean the JSON")
        return 0

    # 1. Write .env: refresh any line whose key we are migrating, append the rest.
    updated = list(lines)
    for field, value in move.items():
        env_name = FIELDS[field]
        line = f"{env_name}={value}"
        for i, raw in enumerate(updated):
            if raw.strip().startswith(f"{env_name}="):
                updated[i] = line
                break
        else:
            updated.append(line)
    if not updated:
        updated = ["# JARVIS secrets - read by core/secrets.py. Do not commit."]
    tmp = ENV_PATH.with_suffix(".env.tmp")
    tmp.write_text("\n".join(updated).rstrip() + "\n", encoding="utf-8")
    os.replace(tmp, ENV_PATH)
    print(f"\n  wrote {ENV_PATH.name} ({len(updated)} lines)")

    # 2. Remove the secret fields from the JSON so only one copy exists.
    removed = [f for f in FIELDS if f in config]
    if removed:
        for field in removed:
            config.pop(field, None)
        backup = CONFIG_PATH.with_suffix(".json.bak")
        backup.write_text(CONFIG_PATH.read_text(encoding="utf-8"), encoding="utf-8")
        ctmp = CONFIG_PATH.with_suffix(".json.tmp")
        ctmp.write_text(json.dumps(config, indent=4) + "\n", encoding="utf-8")
        os.replace(ctmp, CONFIG_PATH)
        print(f"  removed {len(removed)} secret field(s) from config/api_keys.json")
        print(f"  previous contents backed up to {backup.name} - delete it once you are happy")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
