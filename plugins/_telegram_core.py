"""
plugins/_telegram_core.py — the shared spine of the Telegram bridge.

WHY THIS FILE EXISTS
    telegram_remote.py was 2120 lines, over the project's own HUGE_FILE_LINES
    (2000) threshold, which its self-check reports as a critical size finding.
    The fix is not to shuffle lines around but to split along a real seam: this
    module is everything the bridge shares with itself — configuration, the
    shared state dict, the HTTP plumbing and the small pure helpers — so the
    remaining file is only the bridge's behaviour.

    The split is deliberately invisible to the app. Plugins are discovered by
    loading plugins/*.py one at a time, so a `_`-prefixed sibling is not itself
    a plugin and is not offered to the model — it is imported, exactly like the
    existing _telegram_ops.py helper. telegram_remote.py re-exports every name
    defined here, so `from plugins import telegram_remote as tr; tr._api(...)`
    keeps working for anything that already reached into the old module.

STATE LIVES HERE, NOT IN THE BRIDGE
    _state is a single dict mutated from the poller thread, the sender thread,
    the desk watcher and the relay wrapper. Putting it in one module means all
    of them share one object with no import cycle, which is the reason this is
    a module rather than a class.

See plugins/telegram_remote.py for the behaviour and the security model.
"""
from __future__ import annotations

import hmac
import queue
import threading
import time
import unicodedata

# One file, dropped into whatever Mark the person is running. The per-plugin
# settings store is load-bearing here — the bot token and the allowlist live in
# it — but an ImportError would have the loader reject this file and tell the
# user to install a package that has nothing to do with the project. So it
# loads either way and explains itself in a sentence instead.
try:
    from memory.config_manager import (
        get_assistant_name,
        get_plugin_config,
        save_plugin_config,
    )
    _HAS_CONFIG = True
except ImportError:
    _HAS_CONFIG = False

    def get_assistant_name():                        # type: ignore[misc]
        return "JARVIS"

    def get_plugin_config(namespace):                # type: ignore[misc]
        return {}

    def save_plugin_config(namespace, values):       # type: ignore[misc]
        raise RuntimeError("this Mark has no plugin settings store")


# The extras (screen, hardware readout) live in a sibling helper so this file
# stays the size of the thing it is: a security boundary. Plugins are shared one
# file at a time, so a missing helper must not take the bridge down with it —
# the ops it declares simply never appear in the schema, the menu or /help.
try:
    from plugins import _telegram_ops as _ops
except Exception:                                     # noqa: BLE001 — see above
    _ops = None                                       # type: ignore[assignment]

_NS = "telegram_remote"

_API           = "https://api.telegram.org/bot{token}/{method}"
_FILE_API      = "https://api.telegram.org/file/bot{token}/{path}"
_POLL_TIMEOUT  = 20      # long-poll seconds; also the worst-case stop latency
_HTTP_TIMEOUT  = 35      # must exceed _POLL_TIMEOUT
_MAX_AGE       = 120     # refuse messages older than this (seconds)
_FUTURE_SKEW   = 60      # tolerate this much clock skew the other way
_START_GRACE   = 2       # seconds of slack on the start floor
_MAX_TEXT      = 1000    # refuse absurdly long messages
_RATE_MAX      = 20      # messages per window, per chat
_RATE_WINDOW   = 60

_PAIR_WINDOW   = 600     # seconds a pairing window stays armed
_PAIR_TRIES    = 10      # wrong codes, in total, before pairing closes itself
_REFUSE_NOTICE = 600     # seconds between "someone tried" notices at the desk
_SKEW_REFRESH  = 900     # re-measure the clock at least this often

_TG_CHUNK      = 3800    # Telegram's own limit is 4096; leave room
_REPEAT_WINDOW = 60      # a confirm-op must be sent twice inside this
_WATCH_TICK    = 10      # how often the watcher looks at the desk

_AWAY_IDLE     = 600     # seconds of desk silence before an away alert is due
_LEASE_MAX     = 900     # hard ceiling on how long a chat hears SYS lines

_AUTOSTART_WAIT   = 600  # how long to wait for the interface to appear
_AUTOSTART_POLL   = 2.0
_AUTOSTART_SETTLE = 3.0  # ...then this, so the first line is not stepped on

_VOICE_MAX_AGE = 900     # a voice note older than this is not worth acting on


# ── shared state ─────────────────────────────────────────────────────────────

_lock = threading.Lock()
_state: dict = {
    "running":     False,
    "stopping":    False,  # stop asked for, poller not yet wound down
    "stop":        None,   # threading.Event
    "thread":      None,
    "sender":      None,
    "outbox":      None,   # queue.Queue of job dicts
    "orig_log":    None,   # the player's real write_log, while relaying
    "wrapped":     None,   # the wrapper we installed, for identity on removal
    "player":      None,
    "turn_chat":   None,   # chat_id whose turn is currently open
    "turn_open":   False,
    "turn_end":    0.0,    # hard ceiling for this turn
    "turn_quiet":  0.0,    # closes early once the answer has gone quiet
    "bot":         "",
    "started":     0.0,
    "floor_ts":    0.0,    # Telegram-clock moment the bridge began listening
    "pair_until":  0.0,    # monotonic; pairing is armed until then
    "pair_tries":  0,      # wrong codes during the current armed window
    "refused_at":  0.0,    # last time the desk was told about a refused chat
    "stale_at":    0.0,    # last time the desk was told about a clock-dropped message
    "skew":        0.0,    # this machine's clock minus Telegram's, in seconds
    "skew_seen":   [],     # recent samples; the median is used
    "skew_at":     0.0,    # monotonic, last measurement
    "seen":        0,      # accepted commands this run
    "shots":       0,      # pictures sent this run
    "watch":       None,   # the desk watcher thread
    "repeat":      None,   # (chat_id, cmd, expires) — a confirm-op awaiting its second press
    "lease_chat":  None,   # chat still hearing system lines about a pending confirmation
    "lease_until": 0.0,
    "confirm_at":  "",     # the banner title the watcher last saw
    "desk_seen":   0.0,    # last activity-log line that was not ours
    "alerts":      0,      # away alerts pushed this run
    "alert_last":  "",     # the last one, so it is never repeated back to back
    "turn_voice":  False,  # this turn arrived as speech, so answer in kind
    "spoken":      0,      # answers synthesised during this turn
    "heard":       0,      # voice notes understood this run
    "last_file":   None,   # (chat_id, path, expires) — sent from a phone, not yet used
    "files":       0,      # files received this run
    "voice_off":   False,  # a build with no synthesizer was reported once this run
}
_rate: dict[int, list[float]] = {}


# ── helpers ──────────────────────────────────────────────────────────────────

def _http():
    """`requests` is imported on first use, never at module scope.

    Nothing else in the app imports it at startup — measured, it costs 173 ms —
    and plugin discovery executes every plugin file on the launch path. A remote
    channel that is off by default must not be charged to every boot. The same
    mistake the 2.1-second openwakeword import made on the settings drawer.
    """
    import requests                       # noqa: PLC0415 — deliberate, see above
    return requests


def _session():
    """One keep-alive Session per thread.

    Without it every poll pays a fresh TCP connection and TLS handshake — one
    every twenty seconds, for as long as the bridge is up, to the same host. A
    Session is not documented as thread-safe, so the poller and the sender get
    one each rather than sharing.
    """
    try:
        return _http().Session()
    except Exception:
        return None


def _api(sess, token: str, method: str, **kw):
    """One place where a URL is built, so the token appears in one line of code."""
    url = _API.format(token=token, method=method)
    kw.setdefault("timeout", 20)
    if sess is not None:
        return sess.post(url, **kw) if ("json" in kw or "data" in kw or "files" in kw) \
            else sess.get(url, **kw)
    http = _http()
    return http.post(url, **kw) if ("json" in kw or "data" in kw or "files" in kw) \
        else http.get(url, **kw)


def _scrub(text, token: str) -> str:
    """requests puts the full URL — token included — in its exception text."""
    s = str(text)
    if token:
        s = s.replace(token, "<token>")
        # Telegram tokens are "<digits>:<secret>"; scrub the halves too.
        if ":" in token:
            head, _, tail = token.partition(":")
            if len(tail) > 6:
                s = s.replace(tail, "<token>")
            if len(head) > 4:
                s = s.replace(head, "<botid>")
    return s


def _code_matches(sent: str, code: str) -> bool:
    """Constant-time pairing-code comparison that a human can actually pass.

    Two traps, both of which fail as total silence rather than as a wrong answer:

    `hmac.compare_digest` RAISES TypeError on str arguments holding non-ASCII —
    so a pairing code with a Turkish letter in it, or an emoji the phone's
    autocorrect slipped in, threw inside the handler and was swallowed by the
    poll loop's except. Comparing the UTF-8 bytes has no such restriction and is
    still constant-time.

    And phone keyboards capitalise the first letter of a message. A code typed
    in lower case on the desktop arrives capitalised from the phone and never
    matches. Case alone is not enough either: some letters casefold to two code
    points (one letter plus a combining mark), so a capitalised code never equals
    its lower-case form. Both sides are reduced the way the viseme code reduces
    script — NFKD, drop the combining marks, then casefold — which also lets an
    accented letter and its plain form stand in for each other on a keyboard
    that may not have them.

    That costs some entropy, which is why the walls around it now hold: the code
    is one-time, consumed on first use, armed only inside a ten-minute window,
    rate-limited like every other message, and cancelled outright after ten wrong
    guesses from anywhere at all. The allowlist, not this string, is what keeps
    the channel shut afterwards.
    """
    def _reduce(v: str) -> bytes:
        flat = " ".join(str(v or "").split())
        decomposed = unicodedata.normalize("NFKD", flat)
        stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
        return stripped.casefold().encode("utf-8")

    return hmac.compare_digest(_reduce(sent), _reduce(code))


def _note_skew(response) -> None:
    """Learn how far this computer's clock is from Telegram's, from the Date header.

    The freshness check compares a message's timestamp — which Telegram stamps
    with ITS clock — against this machine's. That silently assumed the local
    clock was right. Measured on the machine this was written for, Windows was
    188 seconds behind, so every message looked like it came from the future and
    was dropped before it ever reached the allowlist. Nothing was wrong with the
    token, the code or the bridge; the wall was made of the wrong clock.

    Only SHORT requests are sampled. A long poll can sit open for twenty seconds
    and any layer that flushes headers when the connection opens rather than when
    the body is produced would report a Date that old — poisoning the correction
    with the very wait it is supposed to measure across. And a single sample can
    be an outlier, so the median of the last few is used rather than the latest.
    """
    # email.utils costs a measured 50 ms to import and is reached only when the
    # bridge is actually talking to Telegram, so it is not paid by a launch that
    # never opens the remote — the same reasoning `requests` gets above.
    try:
        from email.utils import parsedate_to_datetime   # noqa: PLC0415

        raw = response.headers.get("Date") if response is not None else None
        if not raw:
            return
        server = parsedate_to_datetime(raw).timestamp()
        now = time.time()
        with _lock:
            samples = _state["skew_seen"]
            samples.append(server - now)
            del samples[:-5]                 # keep the last five
            ordered = sorted(samples)
            _state["skew"] = ordered[len(ordered) // 2]
            _state["skew_at"] = time.monotonic()
    except Exception:
        pass


def _now() -> float:
    """This moment on Telegram's clock, as best we can tell."""
    with _lock:
        return time.time() + _state.get("skew", 0.0)


def _cfg() -> dict:
    return get_plugin_config(_NS)


def _clean_token(raw) -> str:
    """A Telegram token is '<digits>:<secret>' and contains no whitespace.

    Stripping whitespace only would still accept a pasted sentence. This keeps
    the shape check honest so the TEST button fails with a useful sentence
    instead of an opaque 404 from api.telegram.org.
    """
    token = "".join(str(raw or "").split())
    head, sep, tail = token.partition(":")
    if not sep or not head.isdigit() or not tail:
        return ""
    return token


def _parse_ids(raw) -> list[int]:
    out: list[int] = []
    for part in str(raw or "").replace(",", " ").split():
        try:
            out.append(int(part))
        except ValueError:
            continue
    return out


def _log(player, text: str) -> None:
    if not player:
        return
    try:
        player.write_log(text)
    except Exception:
        pass


def _rate_ok(chat_id: int) -> bool:
    """Applied to EVERY message, approved or not.

    The allowlist stops strangers from acting; this stops anyone from making the
    bridge burn CPU or Telegram quota. An unapproved chat that hammers the bot
    is still work for this process, and the pairing window makes a flood of
    guesses worth trying — so the limit has to sit in front of the allowlist
    check, not behind it.
    """
    now = time.time()
    with _lock:
        hits = _rate.setdefault(int(chat_id), [])
        hits[:] = [t for t in hits if now - t < _RATE_WINDOW]
        if len(hits) >= _RATE_MAX:
            return False
        hits.append(now)
        return True