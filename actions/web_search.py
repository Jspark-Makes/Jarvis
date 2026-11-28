# -*- coding: utf-8 -*-
#web_search.py
# This file contains non-ASCII characters (em-dashes, warning symbols) in
# comments and prompts. Without the coding declaration above, Python decodes the
# source with the Windows locale codepage (cp1252 here) and the em-dash byte is
# rejected as an invalid character - the same failure main.py documents at its
# own top. The declaration is what makes this file importable on a non-UTF-8
# locale.
import json
import sys
import threading
import time
from pathlib import Path

# ── Gemini grounding quota circuit breaker ────────────────────────────────────
# The google_search grounding tool has its own small quota, separate from plain
# generation.  Once it is spent every call returns 429 - so retrying it at the
# top of every search only adds a dead round-trip before the DDG fallback runs.
# After a quota error, skip Gemini entirely for a cooldown period.
_QUOTA_COOLDOWN_SEC  = 900          # 15 minutes
_quota_blocked_until = 0.0
_quota_lock          = threading.Lock()


def _gemini_available() -> bool:
    with _quota_lock:
        return time.monotonic() >= _quota_blocked_until


def _note_gemini_error(exc: Exception) -> None:
    """Trip the breaker when the error is a quota / rate-limit rejection."""
    global _quota_blocked_until
    msg = str(exc)
    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
        with _quota_lock:
            already = time.monotonic() < _quota_blocked_until
            _quota_blocked_until = time.monotonic() + _QUOTA_COOLDOWN_SEC
        if not already:
            print(
                "[WebSearch] Gemini grounding quota exhausted - skipping it for "
                f"{_QUOTA_COOLDOWN_SEC // 60} min and serving results from DDG."
            )


class _QuotaCooldown(RuntimeError):
    """Raised instead of calling Gemini while the quota breaker is open."""


def _log_gemini_failure(context: str, exc: Exception) -> None:
    """Log a Gemini failure - silently when it is just the expected cooldown."""
    if isinstance(exc, _QuotaCooldown):
        return          # announced once when the breaker tripped; not a warning
    # ASCII only: this runs on Windows consoles with a legacy codepage, where
    # the warning emoji raised UnicodeEncodeError. Because this function is
    # itself called from inside an except handler, that crash killed the handler
    # and the DDG fallback never ran. A log line must never break the fallback
    # it is reporting on.
    try:
        print(f"[WebSearch] {context} failed ({exc}) - using DDG instead")
    except Exception:
        pass


def _run_bounded(fn, timeout: float, label: str = "task"):
    """Run fn() in a daemon thread; return its result, or None if it overruns."""
    box = [None]

    def _run():
        try:
            box[0] = fn()
        except Exception as e:
            _log_gemini_failure(label, e)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        print(f"[WebSearch] {label} exceeded {timeout:.0f}s - moving on")
    return box[0]

def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR        = _get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"


def _get_api_key() -> str:
    # .env -> process env -> legacy JSON (core/secrets.py).
    from core.secrets import get as _secret
    return _secret("gemini_api_key")


def _gemini_search(query: str) -> str:
    if not _gemini_available():
        raise _QuotaCooldown("Gemini grounding is in quota cooldown")

    from google import genai

    client = genai.Client(api_key=_get_api_key())
    try:
        response = client.models.generate_content(
            model="gemini-flash-latest",
            contents=query,
            config={"tools": [{"google_search": {}}]},
        )
    except Exception as e:
        _note_gemini_error(e)
        raise

    text = ""
    for part in response.candidates[0].content.parts:
        if hasattr(part, "text") and part.text:
            text += part.text

    text = text.strip()
    if not text:
        raise ValueError("Gemini returned an empty response.")
    return text


def _get_ddgs():
    # Returns the DDGS class. The package was renamed duckduckgo-search -> ddgs;
    # the legacy package's endpoints are now rejected by DuckDuckGo (news() gets
    # a 403 Ratelimit, text() silently returns zero results), so warn loudly if
    # we end up on it instead of failing in silence.
    try:
        from ddgs import DDGS
        return DDGS
    except ImportError:
        from duckduckgo_search import DDGS
        print(
            "[WebSearch] ! Using the deprecated 'duckduckgo-search' package - "
            "DuckDuckGo blocks its endpoints, so every search will come back "
            "empty.  Fix with:  pip install -U ddgs"
        )
        return DDGS


def _ddg_search(query: str, max_results: int = 6) -> list[dict]:
    DDGS = _get_ddgs()
    results = []
    try:
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=max_results):
                results.append({
                    "title":   r.get("title",  ""),
                    "snippet": r.get("body",   ""),
                    "url":     r.get("href",   ""),
                })
    except Exception as e:
        print(f"[WebSearch] ! DDG text() failed: {e}")
    return results


def _ddg_news(query: str, max_results: int = 8) -> list[dict]:
    """DDG news search - returns actual articles, not website homepages."""
    DDGS = _get_ddgs()
    results = []
    try:
        with DDGS() as ddgs:
            for r in ddgs.news(query, max_results=max_results):
                results.append({
                    "title":   r.get("title",  ""),
                    "snippet": r.get("body",   ""),
                    "url":     r.get("url",    ""),
                    "source":  r.get("source", ""),
                })
    except Exception as e:
        print(f"[WebSearch] ! DDG news() failed ({e}) - falling back to text search")
    # Also covers the legacy-package case, where news() returns an empty list
    # instead of raising.
    if not results:
        results = _ddg_search(query, max_results=max_results)
    return results


def _format_ddg(query: str, results: list[dict]) -> str:
    if not results:
        return f"No results found for: {query}"

    lines = [f"Search results for: {query}\n"]
    for i, r in enumerate(results, 1):
        if r.get("title"):   lines.append(f"{i}. {r['title']}")
        if r.get("snippet"): lines.append(f"   {r['snippet']}")
        if r.get("url"):     lines.append(f"   Source: {r['url']}")
        lines.append("")
    return "\n".join(lines).strip()


def _format_news(query: str, results: list[dict]) -> str:
    if not results:
        return f"No news found for: {query}"

    lines = [f"Latest news: {query}\n"]
    for i, r in enumerate(results, 1):
        title = r.get("title", "")
        if not title:
            continue
        src = f"  [{r['source']}]" if r.get("source") else ""
        lines.append(f"{i}. {title}{src}")
        if r.get("snippet"):
            lines.append(f"   {r['snippet'][:140]}")
        if r.get("url"):
            lines.append(f"   {r['url']}")
        lines.append("")
    return "\n".join(lines).strip()


# ── Briefing helper ────────────────────────────────────────────────────────────

def _gemini_headlines(n: int = 5) -> tuple[list[str], str]:
    # Fetches current headlines via Gemini grounded search.
    # Optimised for speed: minimal prompt + strict token cap.
    # Returns (headline_list, raw_text_for_display).
    import re
    from google import genai

    client = genai.Client(api_key=_get_api_key())
    response = client.models.generate_content(
        model="gemini-flash-latest",
        contents=f"Current world news: {n} headlines. Numbered list, titles only.",
        config={"tools": [{"google_search": {}}]},
    )

    raw = ""
    for part in response.candidates[0].content.parts:
        if hasattr(part, "text") and part.text:
            raw += part.text

    headlines = []
    for line in raw.strip().split("\n"):
        line = line.strip()
        if not line:
            continue
        # Only accept lines that begin with a number - skips preamble/closing sentences
        if not re.match(r'^[\d]+[.\)\-]', line):
            continue
        clean = re.sub(r'^[\d]+[.\)\-]\s*', '', line)
        clean = re.sub(r'^\*+\s*',          '', clean).strip()
        if clean and len(clean) > 10:
            headlines.append(clean)

    return headlines[:n], raw.strip()


# ── Modes ──────────────────────────────────────────────────────────────────────

def _search(query: str) -> str:
    """Default search - Gemini grounded, DDG fallback."""
    try:
        return _gemini_search(query)
    except Exception as e:
        _log_gemini_failure("Gemini search", e)
        results = _ddg_search(query)
        return _format_ddg(query, results)


def _news(query: str) -> str:
    # DDG first, Gemini as backup.
    #
    # The old version raced both backends in parallel and kept the first answer.
    # That burned one google_search grounding call on *every* news request -
    # including the startup briefing - even when DDG had already won the race.
    # Grounding has a small quota, so it ran dry after a handful of launches and
    # then 429ed for everything else (research/compare), which are the modes that
    # actually need a synthesised answer.
    #
    # DDG news returns in well under a second and gives raw headlines, which is
    # exactly what the briefing wants, so it goes first and Gemini is only
    # touched when DDG comes back empty.
    gemini_query = f"latest news today: {query}" if query else "top world news today"
    ddg_query    = query if query else "world news today"

    def _ddg_attempt() -> str:
        return _format_news(ddg_query, _ddg_news(ddg_query, max_results=8))

    text = _run_bounded(_ddg_attempt, timeout=5.0, label="DDG news")
    if text and len(text) > 60 and not text.startswith("No news found"):
        return text

    text = _run_bounded(
        lambda: _gemini_search(gemini_query), timeout=6.0, label="Gemini news"
    )
    if text and len(text) > 60:
        return text

    return f"No news found for: {query}"


def _flight(query: str) -> str:
    # Live aircraft / flight tracking.
    #
    # TWO SOURCES, CHOSEN BY WHAT WAS ASKED. A specific flight ("track UAE1",
    # "where is BAW117") needs the GLOBAL feed, because adsb.fi answers per area
    # and the aircraft may be anywhere. A point question ("what's overhead") is
    # cheaper and faster against adsb.fi around the user's own position. If the
    # authenticated client is unavailable, this falls through to the adsb.fi path
    # below unchanged.
    _specific = _flight_callsign_query(query)
    if _specific:
        handled = _flight_by_callsign(_specific)
        if handled is not None:
            return handled
    return _flight_near(query)


def _flight_callsign_query(query: str) -> str:
    """The callsign a request names, or '' when it does not name one.

    Deliberately narrow. "aircraft near Dubai" must NOT become a callsign
    lookup for "NEAR"; only a token that looks like an airline callsign (2-3
    letters then digits, optionally a space) is treated as one.
    """
    import re as _re
    text = (query or "").strip()
    m = _re.search(r"\b([A-Za-z]{2,3})\s?(\d{1,4}[A-Za-z]?)\b", text)
    if not m:
        return ""
    lowered = text.lower()
    # Words that match the shape but are not callsigns.
    if m.group(1).lower() in {"flight", "track", "aircraft", "plane", "near"}:
        return ""
    if _re.search(r"\b(near|overhead|around|above|in)\b", lowered) and "flight" not in lowered:
        return ""
    return f"{m.group(1)}{m.group(2)}".upper()


def _flight_by_callsign(callsign: str) -> str | None:
    """Look one flight up in the global feed. None = caller should fall back."""
    try:
        from core.features.flight import opensky
        if not opensky.configured():
            return None
        hits = opensky.find_callsign(callsign, limit=5)
    except Exception as e:
        print(f"[WebSearch] OpenSky lookup failed ({e}); trying adsb.fi")
        return None

    if not hits:
        return (f"No aircraft with a callsign starting {callsign} is transmitting "
                f"right now. It may be on the ground with its transponder idle, "
                f"outside coverage, or the flight number may be different.")

    lines = [f"{len(hits)} match(es) for {callsign}:"]
    lines += ["  " + opensky.describe(a) for a in hits]
    exact = next((a for a in hits if a.callsign.upper() == callsign), None)
    lead = exact or hits[0]
    source = "the authenticated global ADS-B feed"
    return (f"{opensky.describe(lead)} — from {source}.\n" + "\n".join(lines[1:]))


def _flight_near(query: str) -> str:
    # Live aircraft / flight tracking, by direct ADS-B query.
    #
    # The endpoint below was verified live (it returned real aircraft near
    # Kuwait), which is why this is a direct call rather than a search. A plain
    # web search answers "planes overhead" with Wikipedia articles about
    # aviation, not positions - the data is a live lookup, not a fact.
    #
    # No API key. No new dependency - urllib is stdlib. adsb.fi and
    # airplanes.live are the two openly documented aggregators; airplanes.live
    # 403s without a browser User-Agent, so the UA below is required, not
    # cosmetic.
    import urllib.request
    who = query.strip() or "aircraft near me"

    # Resolve the centre point. Prefer a location remembered about the user over
    # any hardcoded default - a fixed city is silently wrong the moment they
    # travel.
    # Pick up a city named in the query so "aircraft near Dubai" works without
    # a saved location.
    global _last_flight_query
    _last_flight_query = query.strip()
    lat, lon, place = _flight_location()
    if lat is None:
        return (
            "I don't know where to look, sir. Tell me a city or a position, or "
            "save your location and I'll use that."
        )

    url = (f"https://opendata.adsb.fi/api/v2/lat/{lat:.4f}/"
           f"lon/{lon:.4f}/dist/{_FLIGHT_RADIUS_NM}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _FLIGHT_UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
        aircraft = data.get("ac") or data.get("aircraft") or []
    except Exception as e:
        print(f"[WebSearch] flight lookup failed ({e}) - falling back to search")
        steered = (
            f"Live aircraft near {place} right now, from a real-time ADS-B "
            "source (adsb.fi / opensky-network.org). Report callsigns and "
            "altitudes. If no live data is available, say so."
        )
        return _run_bounded(
            lambda: _gemini_search(steered), timeout=12.0, label="flight fallback"
        ) or f"No live flight data available for {place}."

    if not aircraft:
        return f"No aircraft within {_FLIGHT_RADIUS_NM} nautical miles of {place}, sir."

    # Nearest first.
    def _dist(a):
        try:
            return _haversine_nm(lat, lon, float(a["lat"]), float(a["lon"]))
        except Exception:
            return 9_999
    aircraft.sort(key=_dist)
    shown = aircraft[:_FLIGHT_MAX_RESULTS]

    lines = [f"{len(aircraft)} aircraft near {place}:"]
    for a in shown:
        lines.append("  " + _flight_line(a, lat, lon))

    spoken = f"{len(aircraft)} aircraft near {place}. " + "; ".join(
        _flight_line(a, lat, lon) for a in shown[:3]
    ) + "."
    return spoken + "\n" + "\n".join(lines[1:])


def _haversine_nm(lat1, lon1, lat2, lon2) -> float:
    """Great-circle distance in nautical miles."""
    import math
    r_nm = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r_nm * math.asin(math.sqrt(a))


def _flight_line(a: dict, user_lat: float, user_lon: float) -> str:
    """One aircraft as a spoken-friendly fragment."""
    callsign = (a.get("flight") or a.get("call") or "unknown").strip()
    alt = a.get("alt_baro") or a.get("altitude")
    gs = a.get("gs") or a.get("velocity")
    alt_s = f"{alt:,.0f} ft" if isinstance(alt, (int, float)) else "altitude unknown"
    gs_s = f"{gs:.0f} kt" if isinstance(gs, (int, float)) else "speed unknown"
    try:
        d = _haversine_nm(user_lat, user_lon, float(a["lat"]), float(a["lon"]))
        return f"{callsign}, {alt_s}, {gs_s}, {d:.1f} nm away"
    except Exception:
        return f"{callsign}, {alt_s}, {gs_s}"


def _flight_location() -> tuple:
    # Resolve (lat, lon, label) for the flight search.
    #

    # Order: a location saved in memory, then a small city table for explicit
    # requests. Returns (None, None, '') when nothing is known - the caller asks
    # rather than guessing a city, because a hardcoded default is wrong the
    # moment the user travels.
    # 1. Remembered location.
    try:
        from memory.memory_manager import load_memory
        mem = load_memory()
        for cat in (mem.get("identity", {}), mem.get("preferences", {})):
            for key in ("location", "home_location", "city", "home_city"):
                entry = cat.get(key)
                val = entry.get("value") if isinstance(entry, dict) else None
                if isinstance(val, str) and val.strip():
                    hit = _CITY_TABLE.get(val.strip().lower())
                    if hit:
                        return hit[0], hit[1], val.strip().title()
                elif isinstance(val, (list, tuple)) and len(val) == 2:
                    try:
                        return float(val[0]), float(val[1]), "saved location"
                    except (TypeError, ValueError):
                        pass
    except Exception:
        pass
    # 2. A city named anywhere in the query, not just an exact match - the
    #    caller passes a sentence like 'aircraft near Kuwait City', so scan for
    #    a known city name inside it. Longest name first so 'kuwait city' beats
    #    the shorter 'kuwait'.
    q = (_last_flight_query or "").strip().lower()
    if q:
        for name in sorted(_CITY_TABLE, key=len, reverse=True):
            if name in q:
                lat, lon = _CITY_TABLE[name]
                return lat, lon, name.title()
    return (None, None, "")

# Cities the flight mode understands without a geocoder. Extend as needed.
_CITY_TABLE = {
    "kuwait city": (29.3759, 47.9774),
    "kuwait": (29.3759, 47.9774),
    "hawalli": (29.3326, 48.0289),
    "salmiya": (29.3339, 48.0760),
    "dubai": (25.2048, 55.2708),
    "doha": (25.2854, 51.5310),
    "riyadh": (24.7136, 46.6753),
    "istanbul": (41.0082, 28.9784),
    "london": (51.5074, -0.1278),
    "new york": (40.7128, -74.0060),
}

_last_flight_query = ""
_FLIGHT_RADIUS_NM = 25
_FLIGHT_MAX_RESULTS = 6
_FLIGHT_UA = "JARVIS/1.0 (flight tracking)"


def _research(query: str) -> str:
    # Deep dive - asks Gemini for a comprehensive answer with context.
    # Falls back to a wider DDG fetch.
    research_query = (
        f"Comprehensive, detailed explanation of: {query}. "
        "Include background context, key facts, current state, and important nuances."
    )
    try:
        return _gemini_search(research_query)
    except Exception as e:
        _log_gemini_failure("Gemini research", e)
        results = _ddg_search(query, max_results=10)
        return _format_ddg(query, results)


def _price(query: str) -> str:
    """Product price lookup - searches for current market prices."""
    price_query = f"current price of {query} - how much does it cost today"
    try:
        return _gemini_search(price_query)
    except Exception as e:
        _log_gemini_failure("Gemini price", e)
        results = _ddg_search(f"{query} price buy", max_results=6)
        return _format_ddg(query, results)


def _compare(items: list[str], aspect: str) -> str:
    query = (
        f"Compare {', '.join(items)} in terms of {aspect}. "
        "Give specific facts and data."
    )
    try:
        return _gemini_search(query)
    except Exception as e:
        _log_gemini_failure("Gemini compare", e)

    all_results: dict[str, list] = {}
    for item in items:
        try:
            all_results[item] = _ddg_search(f"{item} {aspect}", max_results=3)
        except Exception:
            all_results[item] = []

    lines = [f"Comparison - {aspect.upper()}", "─" * 40]
    for item in items:
        lines.append(f"\n▸ {item}")
        for r in all_results.get(item, [])[:2]:
            if r.get("snippet"):
                lines.append(f"  • {r['snippet']}")
            if r.get("url"):
                lines.append(f"    {r['url']}")
    return "\n".join(lines)


# ── Public entry point ─────────────────────────────────────────────────────────

def web_search(
    parameters:     dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    query  = params.get("query", "").strip()
    mode   = params.get("mode",  "search").lower().strip()
    items  = params.get("items", [])
    aspect = params.get("aspect", "general").strip() or "general"

    if not query and not items:
        return "Please provide a search query."

    if items and mode not in ("compare",):
        mode = "compare"

    if player:
        player.write_log(f"[Search:{mode}] {query or ', '.join(items)}")

    print(f"[WebSearch] 🔍 mode={mode!r}  query={query!r}")

    try:
        if mode == "compare" and items:
            return _compare(items, aspect)
        if mode == "news":
            return _news(query)
        if mode == "research":
            return _research(query)
        if mode == "price":
            return _price(query)
        if mode == "flight":
            return _flight(query)
        return _search(query)

    except Exception as e:
        print(f"[WebSearch] ❌ All backends failed: {e}")
        return f"Search failed: {e}"
