"""
JARVIS plugin — Language tutor.

The assistant already detects the language you speak and adapts. This makes the
learning deliberate: while tutor mode is on, JARVIS corrects your target-language
mistakes inline, tracks the vocabulary you have met, and can quiz you on it using
the existing quiz plugin.

HOW IT WORKS WITHOUT A SEPARATE MODEL
    Corrections are produced by the model already in the conversation — this
    plugin supplies the FRAME (which language, what level, how strict) and the
    STORE (vocabulary seen). The model does the teaching; this keeps the count
    and the history. That is the same division document_review and quiz use, and
    it means no extra API calls and full awareness of what you already know.

VOCABULARY STORE
    memory/vocab_<lang>.json, one file per language, each entry {word: {seen,
    translation}}. Bounded so it does not grow without limit. "Review vocab"
    hands the list to the quiz plugin, so drilling reuses machinery that exists.

State (which language, on/off) lives in memory/tutor_state.json and is read back
by main.py so the running session knows to correct.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATE_FILE = BASE_DIR / "memory" / "tutor_state.json"
_MAX_WORDS = 500

PLUGIN = {
    "name": "language_tutor",
    "description": (
        "Turns JARVIS into a language tutor: corrects the user's mistakes in a "
        "target language inline, tracks vocabulary they have met, and quizzes "
        "them on it. Use for: 'tutor me in Spanish', 'help me learn French', "
        "'correct my German', 'stop tutoring', 'review my vocabulary', 'quiz me "
        "on my words'. Use this — not quiz — when the goal is LEARNING a language "
        "across a session rather than a one-off test."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["start", "stop", "status", "review", "add_word", "known"],
                "description": "Manage tutor mode or the vocabulary list.",
            },
            "language": {
                "type": "STRING",
                "description": "The target language to tutor, e.g. 'Spanish', 'Japanese'.",
            },
            "level": {
                "type": "STRING",
                "enum": ["beginner", "intermediate", "advanced"],
                "description": "Rough proficiency level, to calibrate corrections.",
            },
            "word": {
                "type": "STRING",
                "description": "A word to record, for add_word.",
            },
            "translation": {
                "type": "STRING",
                "description": "Its meaning, for add_word.",
            },
        },
        "required": [],
    },
}


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save(path: Path, data) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _vocab_path(lang: str) -> Path:
    safe = "".join(c for c in (lang or "unknown").lower() if c.isalnum())[:24] or "unknown"
    return BASE_DIR / "memory" / f"vocab_{safe}.json"


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(msg)
        except Exception:
            pass


def _state() -> dict:
    return _load(STATE_FILE, {})


def is_active() -> dict:
    """Read by main.py so the running session can apply tutor behaviour.

    Returns {} when off, else {'language', 'level'}. Kept as a plain function so
    main.py's _build_config can fold a short instruction into the system prompt
    without importing anything from this plugin."""
    s = _state()
    return s if s.get("active") else {}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "start").strip().lower()
    language = (parameters.get("language") or "").strip()
    level = (parameters.get("level") or "intermediate").strip().lower()

    if action == "status":
        s = _state()
        if not s.get("active"):
            return "Tutor mode is off."
        v = _load(_vocab_path(s.get("language", "")), {})
        return (f"Tutoring you in {s.get('language')} at {s.get('level')} level. "
                f"{len(v)} word(s) tracked.")

    if action == "stop":
        s = _state()
        s["active"] = False
        _save(STATE_FILE, s)
        return "Tutor mode off. I'll stop correcting."

    if action == "add_word":
        s = _state()
        lang = language or s.get("language")
        if not lang:
            return "Which language is that word in?"
        word = (parameters.get("word") or "").strip()
        if not word:
            return "What's the word?"
        vocab = _load(_vocab_path(lang), {})
        entry = vocab.get(word, {"seen": 0, "translation": ""})
        entry["seen"] = entry.get("seen", 0) + 1
        if parameters.get("translation"):
            entry["translation"] = parameters["translation"].strip()
        entry["last"] = time.time()
        vocab[word] = entry
        # Bound the store: keep the most-recently-seen words.
        if len(vocab) > _MAX_WORDS:
            keep = sorted(vocab.items(), key=lambda kv: kv[1].get("last", 0), reverse=True)[:_MAX_WORDS]
            vocab = dict(keep)
        _save(_vocab_path(lang), vocab)
        return f"Noted '{word}' in your {lang} vocabulary."

    if action == "known":
        s = _state()
        lang = language or s.get("language")
        vocab = _load(_vocab_path(lang), {})
        if not vocab:
            return f"You haven't logged any {lang or ''} vocabulary yet."
        words = sorted(vocab.keys(), key=lambda w: -vocab[w].get("seen", 0))[:20]
        return f"Words you've met in {lang} ({len(vocab)} total): " + ", ".join(words)

    if action == "review":
        s = _state()
        lang = language or s.get("language", "")
        vocab = _load(_vocab_path(lang), {})
        if not vocab:
            return (f"I don't have any {lang or ''} vocabulary stored yet. Keep talking "
                    "to me in the language and I'll build the list.")
        # Hand off to the quiz plugin's flow: the model writes questions from these words.
        words = list(vocab.keys())[:15]
        _log(player, f"SYS: Vocabulary review — {len(words)} words")
        return (
            f"Here are the user's {lang} words to test:\n"
            + ", ".join(words)
            + "\n\nNow write a short quiz using these words and call the quiz tool, "
              "or ask them to use each in a sentence. Keep it at their level. "
              "(Alternatively, call quiz directly with questions you write from these words.)"
        )

    # start
    if not language:
        return "Which language would you like to practise?"

    state = {
        "active": True,
        "language": language,
        "level": level,
        "started": time.time(),
    }
    _save(STATE_FILE, state)

    # Seed a memory note so the tutoring persists across sessions.
    try:
        from memory.memory_manager import remember
        remember("language_tutoring",
                 f"Is learning {language} at {level} level via tutor mode.", "identity")
    except Exception:
        pass

    _log(player, f"SYS: Tutor mode on — {language} ({level})")
    return (
        f"Tutor mode on for {language} at {level} level. From now on, when you write "
        f"or speak {language}, I'll gently correct mistakes inline — showing the "
        f"fixed version and the reason briefly, without breaking the conversation. "
        f"I'll also track the words you use so we can review them later."
    )
