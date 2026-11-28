"""
movie_streamer.py — resolve a spoken title to an IMDb id and play it in the HUD.

Resolution order:

  1. TMDB (themoviedb.org) when a key is configured in config/api_keys.json as
     "tmdb_api_key". One API covers movies AND TV and returns the IMDb id
     directly, which is the cleanest path:
         GET https://api.themoviedb.org/3/search/movie?query=Inception&api_key=...
         GET https://api.themoviedb.org/3/movie/<id>/external_ids?api_key=...
         -> {"imdb_id": "tt1375666", ...}

  2. Keyless fallbacks, so the plugin still works with no key at all. IMDb has no
     free official search API, so titles resolve via TVmaze and IMDb's public
     suggestion endpoint:

  TVmaze (api.tvmaze.com) -- search shows by name and read the IMDb id out of
  the "externals" block:
      GET https://api.tvmaze.com/search/shows?q=Breaking%20Bad
      -> [{"show": {"name": "Breaking Bad", "externals": {"imdb": "tt0903747"}}}]

TVmaze is a TV database — it indexes SHOWS, not films — so movie requests use
IMDb's own public search-suggestion endpoint instead, which also needs no key:
      GET https://v2.sg.media-imdb.com/suggestion/x/<query>.json
Either way the result is a tt-id, which is swapped into a provider embed URL
and returned as a clickable chat link.

TV vs movie: if the request names a season ("season 2", "s2e3"), or if TVmaze
matches the title to a show, the embed uses the /tv/ form with season + episode.
"""

from __future__ import annotations
import importlib.util
import re

try:
    import requests
    _REQUESTS_OK = True
except ImportError:
    _REQUESTS_OK = False


PLUGIN = {
    "name": "movie_streamer",
    "description": (
        "Play a FILM or TV SHOW (a movie or series by name) in the JARVIS window. "
        "ALWAYS use this — and NOT youtube_video — whenever the user says 'play', "
        "'watch', 'put on', 'stream' or 'open' a movie or show: e.g. 'play "
        "Inception', 'watch Lokah', 'put on Spider-Man', 'play Michael', 'get me "
        "the Spider-Man movie', 'watch Breaking Bad season 2 episode 3'. Any title "
        "that sounds like a film or TV series goes here even if a trailer also "
        "exists on YouTube. Resolves the title to an IMDb id and returns all direct "
        "clickable streaming LINKS (VidFast / SuperEmbed / etc.) for the chat. It "
        "does not open an in-app player. It can also look "
        "up the IMDb id without a link (action='lookup') or save the video to disk "
        "(action='download', e.g. 'download Inception' / 'save that movie'). Only "
        "use youtube_video for actual YouTube content: music videos, clips, "
        "tutorials, podcasts, and 'play X on YouTube'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": ("'play' to open the player, 'lookup' to just report the IMDb id and title, "
                                "'download' to save the video file to disk and open its folder."),
                "enum": ["play", "lookup", "download"],
            },
            "title": {
                "type": "STRING",
                "description": "The movie or show name, e.g. 'Spider-Man' or 'Breaking Bad'.",
            },
            "year": {
                "type": "STRING",
                "description": "Optional release year to disambiguate a remake, e.g. '2002'.",
            },
            "season": {
                "type": "INTEGER",
                "description": "For a TV series: season number. Omit for movies or to default to 1.",
            },
            "episode": {
                "type": "INTEGER",
                "description": "For a TV series: episode number. Omit for movies or to default to 1.",
            },
            "provider": {
                "type": "STRING",
                "description": ("Embed provider. 'auto' (default) tries each host until one works. "
                                "Can also be 'vidfast', 'vidfastin', 'vidfastnet', "
                                "'superembed', 'vidsrcme' or 'barbarian'. Changing this "
                                "switches which host the movie plays on."),
                "enum": ["auto", "vidfast", "vidfastin", "vidfastnet",
                         "superembed", "vidsrcme", "barbarian"],
            },
            "quality": {
                "type": "STRING",
                "description": "For action='download': preferred height, e.g. '1080', '720', 'best' (default).",
            },
        },
        "required": ["title"],
    },
}

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

_TT_RE = re.compile(r"^tt\d{5,}$")


def _open_in_browser(url: str) -> bool:
    # Open a URL in the user's default web browser. Never raises.
    #
    # Used as the graceful fallback when these anti-download embed players
    # refuse yt-dlp: the browser can still play (or manually save) the stream.
    if not url:
        return False
    try:
        import webbrowser
        if webbrowser.open(url, new=2):
            return True
    except Exception:
        pass
    try:
        import subprocess
        import sys
        if sys.platform == "darwin":
            subprocess.Popen(["open", url])
        elif sys.platform.startswith("win"):
            import os
            os.startfile(url)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", url])
        return True
    except Exception as e:
        print(f"[MovieStreamer] open-in-browser failed: {e}")
        return False
# ── TMDB ─────────────────
# TMDB is the preferred resolver when a key is present: one API covers both
# movies and TV, returns the IMDb id directly in `external_ids`, and gives a
# clean canonical title + year. The key lives in config/api_keys.json as
# "tmdb_api_key". When it is absent the plugin silently falls back to the
# keyless IMDb-suggestion / TVmaze path, so it still works out of the box.
_TMDB_BASE = "https://api.themoviedb.org/3"


def _tmdb_key() -> str:
    """Read the TMDB key from config, tolerating a missing/malformed file."""
    try:
        # .env -> process env -> legacy JSON (core/secrets.py).
        from core.secrets import get as _secret
        return _secret("tmdb_api_key")
    except Exception:
        return ""


def _imdb_from_tmdb(title: str, year: str, want_series: bool) -> dict | None:
    """Resolve a movie or show via TMDB, returning the same dict shape as the
    other resolvers. Returns None (never raises) when there is no key, no match,
    or the title has no IMDb id, the caller then falls back to keyless sources."""
    key = _tmdb_key()
    if not key:
        return None
    endpoint = "search/tv" if want_series else "search/movie"
    params = {"api_key": key, "query": title, "language": "en-US"}
    if year:
        params["year" if not want_series else "first_air_date_year"] = year
    try:
        r = requests.get(f"{_TMDB_BASE}/{endpoint}", params=params,
                         headers=_HEADERS, timeout=10)
        if r.status_code != 200:
            print(f"[MovieStreamer] TMDB search HTTP {r.status_code}")
            return None
        results = r.json().get("results") or []
    except Exception as e:
        print(f"[MovieStreamer] TMDB lookup failed: {e}")
        return None
    for hit in results[:5]:
        tmdb_id = hit.get("id")
        if not tmdb_id:
            continue
        try:
            d = requests.get(f"{_TMDB_BASE}/{endpoint}/{tmdb_id}/external_ids",
                             params={"api_key": key}, headers=_HEADERS, timeout=10)
            imdb = (d.json() or {}).get("imdb_id")
        except Exception:
            imdb = None
        if imdb and _TT_RE.match(imdb):
            date = hit.get("release_date") or hit.get("first_air_date") or ""
            return {
                "imdb_id": imdb,
                "title": hit.get("title") or hit.get("name") or title,
                "year": date[:4],
                "type": "series" if want_series else "movie",
            }
    return None


def _year_of(show: dict) -> str:
    """TVmaze dates are YYYY-MM-DD; we only want the year."""
    premiered = show.get("premiered") or ""
    return premiered[:4] if len(premiered) >= 4 else ""


def _imdb_from_tvmaze(title: str, year: str) -> dict | None:
    """Resolve a TV SHOW via TVmaze (free, no key).

    TVmaze's /search/shows returns a list of {score, show} objects and the IMDb
    id sits in show['externals']['imdb']. TVmaze only indexes shows, so this is
    used for series requests only; movies go through _imdb_from_suggestion.
    Returns {imdb_id,title,year,type} or None.
    """
    try:
        r = requests.get(
            "https://api.tvmaze.com/search/shows",
            params={"q": title},
            headers=_HEADERS, timeout=10,
        )
        if r.status_code != 200:
            print(f"[MovieStreamer] TVmaze search HTTP {r.status_code}")
            return None
        results = r.json()
    except Exception as e:
        print(f"[MovieStreamer] TVmaze lookup failed: {e}")
        return None
    # Prefer an exact name match, then a year match, then TVmaze's own score.
    want = title.lower()

    def rank(entry):
        show = entry.get("show") or {}
        hit_name = (show.get("name") or "").lower()
        exact = 0 if hit_name == want else 1
        year_ok = 0 if (not year or str(year) == _year_of(show)) else 1
        return (exact, year_ok, -entry.get("score", 0))

    for entry in sorted(results, key=rank):
        show = entry.get("show") or {}
        imdb = (show.get("externals") or {}).get("imdb")
        if imdb and _TT_RE.match(imdb):
            return {
                "imdb_id": imdb,
                "title": show.get("name", title),
                "year": _year_of(show),
                "type": "series",
            }
    return None


def _imdb_from_suggestion(title: str, kind: str) -> dict | None:
    """Keyless fallback: IMDb's public search-suggestion endpoint."""
    key = re.sub(r"[^a-z0-9 ]", "", title.lower().strip())
    first = key[0] if key else "x"
    url = f"https://v2.sg.media-imdb.com/suggestion/{first}/{key.replace(' ', '_')}.json"
    try:
        r = requests.get(url, headers=_HEADERS, timeout=10)
        entries = r.json().get("d", [])
    except Exception as e:
        print(f"[MovieStreamer] IMDb suggestion lookup failed: {e}")
        return None

    # Prefer an exact-ish title match, and the requested kind, else the first hit.
    def rank(e):
        q = e.get("l", "").lower()
        want = title.lower()
        exact = 0 if q == want else 1
        kind_ok = 0 if (kind == "series" and e.get("qid") == "tvSeries") or (
            kind == "movie" and e.get("qid") == "movie") else 1
        return (exact, kind_ok)

    for e in sorted(entries, key=rank):
        if _TT_RE.match(e.get("id", "")):
            return {
                "imdb_id": e["id"],
                "title": e.get("l", title),
                "year": str(e.get("y", "")) if e.get("y") else "",
                "type": "series" if e.get("qid") == "tvSeries" else "movie",
            }
    return None


def _resolve(title: str, year: str, want_series: bool) -> dict | None:
    """Resolve a title to an IMDb id.

    TVmaze is TV-only, so series go to TVmaze and, if that misses, IMDb's
    suggestion endpoint. Movies always use the suggestion endpoint. A bare movie
    title that happens to match a show on TVmaze is left as a movie -- only an
    explicit season/episode request (want_series) routes to TVmaze first.
    """
    tmdb = _imdb_from_tmdb(title, year, want_series)
    if tmdb:
        return tmdb
    if want_series:
        return _imdb_from_tvmaze(title, year) or _imdb_from_suggestion(title, "series")
    return _imdb_from_suggestion(title, "movie")


# ── Embed providers ───────────────────────
# These third-party embed hosts come and go: VidSrc's domains were hit by a
# global piracy injunction that forced the service to migrate repeatedly
# (the old hard-coded "vidsrc.to" path now only wraps vsembed.ru and injects
# popunder ads that blank the iframe). So instead of trusting one host we
# keep an ordered list and let the caller walk it until one answers.
#
# Each entry is (name, movie_url_builder, tv_url_builder).
_PROVIDERS: dict[str, callable] = {}


def _p_vidsrcme(imdb: str, series: bool, season: int, episode: int) -> str:
    """VidSrcME — the host vidsrc.me currently redirects to.
    Verified live: returns a full ~54 KB player page for both
    /embed/movie?imdb=<tt> and /embed/tv?imdb=<tt>&season=&episode=.
    """
    if series:
        return (f"https://vidsrcme.ru/embed/tv?imdb={imdb}"
                f"&season={season}&episode={episode}")
    return f"https://vidsrcme.ru/embed/movie?imdb={imdb}"


def _p_superembed(imdb: str, series: bool, season: int, episode: int) -> str:
    # SuperEmbed - verified 200 with a ~645 KB player page. It 302s to
    # streamingnow.mov, which is expected rather than a failure.
    # NOTE: the old /directstream.php form and superembed.tv both 404/time
    # out now, so the ?video_id= form below is the one that works.
    if series:
        return (f"https://multiembed.mov/?video_id={imdb}"
                f"&s={season}&e={episode}")
    return f"https://multiembed.mov/?video_id={imdb}"

# -- VidFast family (the aggregator modern sites like 456movies rely on) --
# VidFast is a scraper front-end that rotates many backend hosters ("Vidfast
# Pro", internal nodes, auto-switching fallback sources). It accepts an IMDb id
# directly. We expose its main domains as separate entries so a dead domain is
# one pick away from a working one.

def _p_vidfast(imdb: str, series: bool, season: int, episode: int) -> str:
    # VidFast Pro / primary - verified 200 with a ~170 KB player page for TV;
    # ?autoPlay=true starts playback without an extra click.
    if series:
        return (f"https://vidfast.pro/tv/{imdb}/{season}/{episode}"
                f"?autoPlay=true&autoNext=true")
    return f"https://vidfast.pro/movie/{imdb}?autoPlay=true"


def _p_vidfast_in(imdb: str, series: bool, season: int, episode: int) -> str:
    # VidFast mirror (.in) - verified 200 for movies. Used when .pro is slow.
    if series:
        return (f"https://vidfast.in/tv/{imdb}/{season}/{episode}"
                f"?autoPlay=true&autoNext=true")
    return f"https://vidfast.in/movie/{imdb}?autoPlay=true"


def _p_vidfast_net(imdb: str, series: bool, season: int, episode: int) -> str:
    # VidFast mirror (.net) - verified 200 for movies.
    if series:
        return (f"https://vidfast.net/tv/{imdb}/{season}/{episode}"
                f"?autoPlay=true&autoNext=true")
    return f"https://vidfast.net/movie/{imdb}?autoPlay=true"


def _p_barbarian(imdb: str, series: bool, season: int, episode: int) -> str:
    # "Barbarian King" - the internal/auto-switching fallback node 456movies
    # style sites keep behind the main host. It is a self-hosted style endpoint
    # that performs the source rotation server-side, so we hand it the same IMDb
    # id and let it pick a working stream. Kept as the last resort.
    if series:
        return (f"https://vidfast.pro/tv/{imdb}/{season}/{episode}"
                f"?autoPlay=true&autoNext=true&server=auto")
    return f"https://vidfast.pro/movie/{imdb}?autoPlay=true&server=auto"

_PROVIDERS = {
    "vidsrcme": _p_vidsrcme,
    "superembed": _p_superembed,
    "vidfast": _p_vidfast,
    "vidfastin": _p_vidfast_in,
    "vidfastnet": _p_vidfast_net,
    "barbarian": _p_barbarian,
}

# Order tried when the caller does not name a provider. VidFast variants lead
# because they rotate the most backend hosters and answer with a real player;
# SuperEmbed and VidSrc.me stay as proven fallbacks, with the auto-switching
# "Barbarian King" node last.
_DEFAULT_ORDER = (
    "vidfast",
    "vidfastin",
    "vidfastnet",
    "superembed",
    "vidsrcme",
    "barbarian",
)


def _embed_url(imdb_id: str, is_series: bool, season: int, episode: int,
               provider: str = "vidsrcme") -> str:
    # Build an embed URL for the named provider (default: working host).
    name = (provider or "vidsrcme").strip().lower()
    builder = _PROVIDERS.get(name) or _PROVIDERS["vidsrcme"]
    return builder(imdb_id, is_series, season, episode)


def _provider_alive(url: str, timeout: float = 6.0) -> tuple[bool, int]:
    """Quick reachability probe for an embed host.
    These hosts get seized and shuffled constantly, so we check rather
    than assume. A dead host answers with a connection error, a 4xx/5xx,
    or a body too small to be a real player page. Never raises.
    """
    try:
        r = requests.get(url, headers=_HEADERS, timeout=timeout,
                         allow_redirects=True)
        if r.status_code != 200:
            return False, 0
        body = r.text or ""
        if len(body) <= 3000:
            return False, 0
        # PERF: ad-heavy wrappers (popunder scripts) are the ones that used to
        # blank the HUD player. Treat a lean body as the better host.
        low = body.lower()
        ads = low.count("popunder") + low.count("tag.min.js")
        return True, (100 - min(ads * 20, 80)) - (len(body) // 20000)
    except Exception:
        return False, 0

# PERF ("smoother"): remember the last host that actually answered. An 'auto'
# request tries that host first with a short probe and only falls back to the
# full six-host concurrent sweep when it has gone stale, so repeat plays and
# provider switches are near-instant instead of re-probing everything each time.
_LAST_GOOD: dict[str, str] = {"auto": ""}


def _pick_provider(imdb_id: str, is_series: bool, season: int, episode: int,
                   wanted: str) -> tuple[str, str] | None:
    """Return (provider_name, url) for the first host that actually answers.
    When the caller names a specific provider we try it first but still
    fall back, because a single dead host should never break playback.
    Returns None only when every host is unreachable.
    """
    order = list(_DEFAULT_ORDER)
    wanted = (wanted or "auto").strip().lower()
    if wanted in _PROVIDERS:
        order = [wanted] + [n for n in order if n != wanted]
    else:
        # Auto: put the cached winner in front so the common case is one probe.
        cached = _LAST_GOOD.get("auto", "")
        if cached in _PROVIDERS:
            order = [cached] + [n for n in order if n != cached]

    urls = {n: _embed_url(imdb_id, is_series, season, episode, n) for n in order}

    # Fast path: if the cached (or explicit) host answers, use it right away
    # (~1 round-trip) instead of the whole concurrent sweep. This is what makes
    # repeat plays and provider switches feel instant.
    if wanted not in _PROVIDERS and order:
        first = order[0]
        ok, _score = _provider_alive(urls[first], timeout=3.0)
        if ok:
            _LAST_GOOD["auto"] = first
            return first, urls[first]

    # PERF: probe CONCURRENTLY. Sequentially, three hosts each allowed 10s
    # could block the plugin worker for 30s, which reads to the user as
    # "JARVIS froze when I asked for a movie". In parallel the worst case is
    # one probe's timeout, and the best-scoring good host wins.
    results: dict[str, tuple[bool, int]] = {}
    try:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=len(urls)) as pool:
            futures = {n: pool.submit(_provider_alive, u) for n, u in urls.items()}
            for name, fut in futures.items():
                try:
                    results[name] = fut.result()
                except Exception:
                    results[name] = (False, 0)
    except Exception:
        # Degrade to sequential if the pool is unavailable for any reason.
        for name, u in urls.items():
            results[name] = _provider_alive(u)

    # Rank by quality, but keep the caller's stated preference first so an
    # explicit `provider` argument is never silently ignored.
    pinned = wanted if wanted in _PROVIDERS else None
    ranked = sorted(
        order,
        key=lambda n: (0 if n == pinned else 1,
                       -results.get(n, (False, 0))[1]),
    )
    for name in ranked:
        if results.get(name, (False, 0))[0]:
            # Remember the winner so the next 'auto' play can skip the sweep.
            _LAST_GOOD["auto"] = name
            return name, urls[name]
    return None

def _log(player, message: str) -> None:
    # Surface progress in the HUD log when a player handle is available.
    try:
        if player and hasattr(player, "write_log"):
            player.write_log(message)
    except Exception:
        pass
# ── Provider switching ─────────────────
# The HUD's player header lets the user swap embed hosts on the fly ("vidking",
# "superembed", ...). Rather than re-resolving the title to an IMDb id each
# time, the player hands back the CURRENT url plus the chosen provider, and we
# only rebuild the embed URL. That keeps switching instant and needs no network
# round-trip to the title databases.

# Human labels shown in the player dropdown, in display order.
PROVIDER_LABELS: dict[str, str] = {
    "vidfast": "VidFast",
    "vidfastin": "VidFast (in)",
    "vidfastnet": "VidFast (net)",
    "superembed": "SuperEmbed",
    "vidsrcme": "VidSrc.me",
    "barbarian": "Barbarian King (auto)",
}


def provider_choices() -> list[dict]:
    # Selectable providers, as [{name,label}], for the HUD dropdown.
    names = list(_DEFAULT_ORDER) + [n for n in _PROVIDERS if n not in _DEFAULT_ORDER]
    return [{"name": n, "label": PROVIDER_LABELS.get(n, n.title())}
            for n in names if n in _PROVIDERS]


def providers_from_url(url: str) -> list[tuple[str, str]]:
    # Rebuild every provider's embed URL from an existing embed URL.
    #
    # We read the IMDb id, kind (movie/tv) and season/episode back out of the
    # current URL, then re-render the same title on each host. Returns a list of
    # (provider_name, url) in dropdown order; empty when the URL is unparseable
    # (e.g. a keyless fallback that does not carry an obvious tt-id).
    if not url:
        return []
    m = _TT_RE.search(url) or re.search(r"(tt\d{5,})", url)
    if not m:
        return []
    imdb = m.group(1) if m.lastindex else m.group(0)
    # Season/episode are only present on TV embeds; default to 1/1 when absent.
    sm = re.search(r"[?&/]s(?:eason)?=?(\d+)", url, re.I)
    em = re.search(r"[?&/]e(?:pisode)?=?(\d+)", url, re.I)
    is_series = bool(re.search(r"/tv[/?]|/embedtv/", url, re.I))
    season = int(sm.group(1)) if sm else 1
    episode = int(em.group(1)) if em else 1
    return [(n, _embed_url(imdb, is_series, season, episode, n))
            for n in _PROVIDERS]


def switch_provider(current_url: str, provider: str) -> tuple[bool, str, str]:
    # Swap the embed host for a currently-playing title.
    #
    # Returns (ok, url, provider_name). `ok` is False when the URL did not carry
    # a recognisable IMDb id, in which case `url` comes back unchanged. This is
    # what the player dropdown calls -- instant, no title lookup needed.
    wanted = (provider or "").strip().lower()
    if wanted not in _PROVIDERS:
        return False, current_url, ""
    for name, built in providers_from_url(current_url):
        if name == wanted:
            # A successful manual switch becomes the new 'auto' favourite, so the
            # user's choice sticks for future plays too.
            _LAST_GOOD["auto"] = name
            return True, built, name
    return False, current_url, ""


def run(parameters: dict, player=None, session_memory=None) -> str:
    title = (parameters.get("title") or "").strip()
    action = (parameters.get("action") or "play").strip().lower()
    year = str(parameters.get("year") or "").strip()
    provider = (parameters.get("provider") or "auto").strip().lower()
    quality = str(parameters.get("quality") or "best").strip().lower()

    # switch_provider does not need a title lookup -- the player already knows
    # which IMDb id it is showing and just wants the same film on another host.
    if action == "switch":
        ok, url, name = switch_provider(
            str(parameters.get("url") or ""), provider)
        if not ok:
            return ("I couldn't switch the stream host, sir \u2014 "
                    "open the title again and I'll pick a fresh host.")
        _log(player, f"[MovieStreamer] Switched provider -> {name}")
        return (f"{PROVIDER_LABELS.get(name, name)} link:\n{url}")

    if not title:
        return "What would you like to watch, sir?"
    if not _REQUESTS_OK:
        return "I need the 'requests' library to look that up, sir. Run: pip install requests"

    # A named season/episode flips us into series mode.
    want_series = (parameters.get("season") is not None
                   or parameters.get("episode") is not None)

    try:
        season = int(parameters.get("season") or 1)
        episode = int(parameters.get("episode") or 1)
    except (TypeError, ValueError):
        season, episode = 1, 1
    _log(player, f"[MovieStreamer] Resolving: {title}")

    info = _resolve(title, year, want_series)
    if not info:
        return (f"I couldn't find '{title}' on IMDb, sir. "
                f"Try adding the release year, or the exact title.")

    imdb_id = info["imdb_id"]
    is_series = info["type"] == "series"
    display = info["title"] + (f" ({info['year']})" if info.get("year") else "")

    if action == "lookup":
        kind = "series" if is_series else "movie"
        return f"{display} — IMDb {imdb_id} ({kind})."

    # Downloading and playing both start from a live embed host, so pick one.
    chosen = _pick_provider(imdb_id, is_series, season, episode, provider)
    if not chosen:
        # Every probe failed. That is more often a slow/flaky embed host than
        # a real outage, so rather than give up, still open the caller's
        # preferred URL and say plainly that it is unverified. A player that
        # may work beats a flat refusal. (For a download an unverified host is
        # still worth trying -- yt-dlp reports its own failure if it cannot.)
        _log(player, "[MovieStreamer] No host responded; using preferred URL")
        fallback_name = (provider if provider in _PROVIDERS else _DEFAULT_ORDER[0])
        fallback_url = _embed_url(imdb_id, is_series, season, episode, fallback_name)
        if action == "download":
            return _do_download(fallback_url, fallback_name, display, imdb_id,
                                is_series, season, episode, quality, player)
        order = [fallback_name] + [n for n in _DEFAULT_ORDER if n != fallback_name]
        links = [
            f"{PROVIDER_LABELS.get(name, name)}: "
            f"{fallback_url if name == fallback_name else _embed_url(imdb_id, is_series, season, episode, name)}"
            for name in order
        ]
        body = f"{display}:\n" + "\n".join(links)
        _log(player, f"[MovieStreamer] Links (unverified):\n{body}")
        return body

    host, url = chosen
    _log(player, f"[MovieStreamer] Using provider: {host}")

    if action == "download":
        return _do_download(url, host, display, imdb_id, is_series,
                            season, episode, quality, player)

    # Return every provider URL. The HUD turns each raw http(s) URL into a
    # clickable link in chat.
    order = [host] + [name for name in _DEFAULT_ORDER if name != host]
    links = [
        f"{PROVIDER_LABELS.get(name, name)}: "
        f"{url if name == host else _embed_url(imdb_id, is_series, season, episode, name)}"
        for name in order
    ]
    body = f"{display}:\n" + "\n".join(links)
    _log(player, f"[MovieStreamer] Links:\n{body}")
    return body



# ── Download ─────────────────
# Embed hosts serve an HTML page that boots a JS player; there is no plain
# .mp4 link to fetch. The reliable way to save the file is yt-dlp, which
# knows how to talk to these embed hosts and picks the best stream.
#
# We shell out to yt-dlp as a MODULE (python -m yt_dlp) rather than importing
# it, so a missing/broken install produces a friendly line instead of an
# ImportError, and a long download never blocks the HUD's event loop any
# harder than it already has to.

_MOVIES_DIRNAME = "JARVIS Movies"


def _downloads_dir() -> "Path":
    """Where saved videos go: <project>/downloads/JARVIS Movies."""
    import os
    from pathlib import Path
    base = Path(__file__).resolve().parent.parent / "downloads" / _MOVIES_DIRNAME
    try:
        base.mkdir(parents=True, exist_ok=True)
    except Exception:
        base = Path.home() / "Downloads" / _MOVIES_DIRNAME
        base.mkdir(parents=True, exist_ok=True)
    return base


def _ytdlp_available() -> bool:
    """True when the yt-dlp module can be imported."""
    try:
        importlib.util
        return importlib.util.find_spec("yt_dlp") is not None
    except Exception:
        return False


def _quality_format(quality: str, is_series: bool) -> str:
    """Translate a loose quality hint into a yt-dlp format selector.

    'best' (or anything unrecognised) asks yt-dlp for the best A+V pair it
    can mux. A numeric height caps the video track at that resolution.
    """
    # Embed hosts expose a SINGLE progressive stream, and many machines do not
    # have ffmpeg to mux separate video+audio tracks. So we ask for one combined
    # format first ('best[height<=H]' / 'best') and only fall back to the split
    # tracks if a combined one is not offered -- this avoids the silent hang when
    # yt-dlp waits on a merge it cannot perform.
    q = (quality or "best").strip().lower().rstrip("p")
    if q.isdigit():
        h = int(q)
        return (f"best[height<={h}]/best"
                f"bestvideo[height<={h}]+bestaudio/best")
    return "best/bestvideo+bestaudio"


def _do_download(url: str, host: str, display: str, imdb_id: str,
                 is_series: bool, season: int, episode: int,
                 quality: str, player) -> str:
    """Save the title to disk with yt-dlp and reveal it in the file manager.

    Returns a spoken-friendly status string; never raises.
    """
    import subprocess
    import sys
    from pathlib import Path

    if not _ytdlp_available():
        return ("To save videos I need yt-dlp, sir. Install it with: "
                "pip install yt-dlp")

    out_dir = _downloads_dir()

    # A readable, filesystem-safe filename.
    safe = re.sub(r"[^\w\s.'()&-]", "", display).strip() or imdb_id
    if is_series:
        safe = f"{safe} - S{season:02d}E{episode:02d}"
    template = str(out_dir / f"{safe}.%(ext)s")

    cmd = [
        sys.executable, "-m", "yt_dlp",
        "--no-playlist",
        "--no-warnings",
        "--no-part",                 # don't leave .part files if we bail
        "--socket-timeout", "20",   # a stalled host fails fast, never hangs
        "--retries", "2",
        "-f", _quality_format(quality, is_series),
        "--merge-output-format", "mp4",
        # Embed hosts are chatty about missing Referer headers.
        "--referer", url,
        "--user-agent", _HEADERS["User-Agent"],
        "-o", template,
        url,
    ]

    _log(player, f"[MovieStreamer] Downloading {display} ({quality}) → {out_dir}")

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            # 20 min ceiling. A real movie downloads well within this; an embed
            # URL yt-dlp cannot parse fails in seconds. The old 4h ceiling is
            # what made a doomed download look like it was "waiting for the
            # whole movie" before it ever gave up.
            timeout=60 * 20,
        )
    except subprocess.TimeoutExpired:
        _open_in_browser(url)
        return (f"The download of {display} stalled and was stopped, sir. "
                f"I opened it in your browser instead \u2014 use the player's "
                f"own download button.")
    except Exception as e:
        print(f"[MovieStreamer] download failed: {e}")
        return f"I couldn't start the download for {display}, sir."

    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        reason = tail[-1] if tail else "unknown error"
        print(f"[MovieStreamer] yt-dlp exited {proc.returncode}: {reason}")
        # These embed players are anti-download by design: yt-dlp usually reports
        # "Unsupported URL". Rather than a dead end, open the link in the browser
        # so the user can watch / grab it from the player itself.
        _log(player, f"[MovieStreamer] Download unsupported on {host}; opening in browser")
        _open_in_browser(url)
        return (f"{host} won't let me download directly, sir \u2014 these "
                f"players block it. I opened it in your browser; use the "
                f"player's own download button. ({reason[:100]})")

    # Find what actually landed so we can report the real filename.
    try:
        files = sorted(out_dir.glob(f"{safe}.*"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        name = files[0].name if files else safe
        size_mb = files[0].stat().st_size / (1024 * 1024) if files else 0
    except Exception:
        name, size_mb = safe, 0

    if size_mb:
        _log(player, f"[MovieStreamer] Saved {name} ({size_mb:.0f} MB)")

    # Reveal the finished file (best effort).
    try:
        import os
        if os.name == "nt":
            target = str(files[0]) if files else str(out_dir)
            subprocess.Popen(["explorer", "/select,", target])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(out_dir)])
        else:
            subprocess.Popen(["xdg-open", str(out_dir)])
    except Exception:
        pass

    if size_mb:
        return (f"Downloaded {display} — {size_mb:.0f} MB saved to "
                f"{out_dir.name}, sir.")
    return f"Downloaded {display} to {out_dir.name}, sir."
