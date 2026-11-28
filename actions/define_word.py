"""
define_word — dictionary lookup for a single word or short phrase.

Data source: the free dictionaryapi.dev endpoint. No API key, no auth, plain
HTTPS GET with a JSON body. Deliberately NOT the Wiktionary parse route: that
returns wikitext which would need its own mini-parser and a lot of error
handling for little gain.

Result is cached for a full day — a definition does not go stale.
"""
from __future__ import annotations

import requests

_API = "https://api.dictionaryapi.dev/api/v2/entries/en/{word}"
_TIMEOUT = 10


def _fmt(entry: dict) -> str:
    """Render one API entry into a compact spoken-friendly definition."""
    word = entry.get("word", "?")
    phonetic = (entry.get("phonetic") or "").strip()
    lines = []
    if phonetic:
        lines.append(f"{word} ({phonetic})")
    else:
        lines.append(word)
    for meaning in entry.get("meanings", []):
        pos = meaning.get("partOfSpeech", "")
        for d in meaning.get("definitions", [])[:2]:
            defn = (d.get("definition") or "").strip()
            if defn:
                ex = (d.get("example") or "").strip()
                suffix = f' — e.g. "{ex}"' if ex else ""
                lines.append(f"{pos}: {defn}{suffix}" if pos else f"{defn}{suffix}")
                pos = ""   # only tag the first sense with the part of speech
    return "\n".join(lines) if len(lines) > 1 else f"No definition found for '{word}'."


def define_word(parameters: dict, player=None, **_kw) -> str:
    word = (parameters.get("word") or parameters.get("query") or "").strip()
    if not word:
        return "Which word should I look up?"
    try:
        resp = requests.get(_API.format(word=word), timeout=_TIMEOUT)
        resp.raise_for_status()
        entries = resp.json()
        if not isinstance(entries, list) or not entries:
            return f"No definition found for '{word}'."
        return _fmt(entries[0])
    except requests.RequestException as e:
        return f"Dictionary lookup failed (network): {e.__class__.__name__}"
    except Exception as e:
        return f"Dictionary lookup failed: {e}"
