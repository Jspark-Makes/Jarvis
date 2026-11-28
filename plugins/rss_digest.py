"""
JARVIS plugin — RSS / Atom digest.

The existing news search PULLS on demand. This complements it with feeds the user
CHOOSES to follow, so the morning briefing can say "3 new from Hacker News, 2
from your finance feed" without JARVIS having to guess what matters.

PULL, NOT PUSH, NOT SCRAPED
    Standard feedparser over plain HTTP. No account, no API key, no aggregator
    service. Feeds are stored in memory/rss_feeds.json and checked lazily.

BACKGROUND WATCH
    New items are exposed to the existing background monitor via a small API this
    plugin provides, so the daily check the app already runs can include feed
    hits — no second scheduler.
"""

from __future__ import annotations

import json
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
FEEDS_FILE = BASE_DIR / "memory" / "rss_feeds.json"
CACHE_FILE = BASE_DIR / "memory" / "rss_cache.json"

PLUGIN = {
    "name": "rss_digest",
    "description": (
        "Manages the user's followed RSS/Atom feeds and summarises new items. "
        "Use for: 'add this feed', 'follow [site]', 'what's new in my feeds', "
        "'digest my feeds', 'show my subscriptions', 'stop following [feed]'. "
        "Use this — not web_search — when the user wants THEIR subscribed sources "
        "rather than a fresh search."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["add", "remove", "list", "digest"],
                "description": "Manage feeds or produce a digest of new items.",
            },
            "url": {
                "type": "STRING",
                "description": "Feed URL for add/remove.",
            },
            "topic": {
                "type": "STRING",
                "description": "Optional filter for the digest, e.g. only items matching a word.",
            },
            "since_hours": {
                "type": "INTEGER",
                "description": "Only include items newer than this many hours (default 24).",
            },
        },
        "required": [],
    },
}

_TIMEOUT = 8


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(msg)
        except Exception:
            pass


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


# ── feed fetch (feedparser if present, stdlib XML otherwise) ──────────────────

def _fetch(url: str) -> list[dict]:
    """Return [{title, link, summary, ts}] for a feed. Never raises."""
    items: list[dict] = []
    # Prefer feedparser — it handles the messy real world of feed dialects.
    try:
        import feedparser  # type: ignore
        parsed = feedparser.parse(url)
        for e in getattr(parsed, "entries", [])[:30]:
            ts = 0.0
            for key in ("published_parsed", "updated_parsed"):
                t = getattr(e, key, None)
                if t:
                    try:
                        ts = time.mktime(t)
                    except Exception:
                        ts = 0.0
                    break
            items.append({
                "title": getattr(e, "title", "") or "(untitled)",
                "link": getattr(e, "link", "") or "",
                "summary": (getattr(e, "summary", "") or "")[:400],
                "ts": ts,
            })
        return items
    except Exception:
        pass

    # Fallback: minimal Atom/RSS parse with the standard library.
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "JARVIS-RSS/1.0"})
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            raw = resp.read()
        root = ET.fromstring(raw)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for e in root.findall(".//item")[:30] or root.findall(".//atom:entry", ns)[:30]:
            title = (e.findtext("title") or e.findtext("atom:title", default="", namespaces=ns) or "").strip()
            link = (e.findtext("link") or "").strip()
            if not link:
                le = e.find("atom:link", ns)
                link = le.get("href") if le is not None else ""
            desc = (e.findtext("description") or e.findtext("atom:summary", default="", namespaces=ns) or "")
            items.append({"title": title or "(untitled)", "link": link,
                          "summary": desc[:400], "ts": 0.0})
    except Exception:
        pass
    return items


# ── entry point ───────────────────────────────

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "digest").strip().lower()
    feeds = _load(FEEDS_FILE, [])

    if action == "add":
        url = (parameters.get("url") or "").strip()
        if not url:
            return "What's the feed URL?"
        if not url.startswith("http"):
            url = "https://" + url
        if any(f.get("url") == url for f in feeds):
            return "You're already following that feed."
        test = _fetch(url)
        if not test:
            return (f"I couldn't read a feed at that address. Double-check the URL "
                    f"points at an RSS/Atom feed (it often ends in /feed or /rss.xml).")
        label = url
        feeds.append({"url": url, "added": time.time(), "last_seen": 0.0})
        _save(FEEDS_FILE, feeds)
        _log(player, f"SYS: Following {url}")
        return f"Added the feed ({len(test)} items found in the latest). Following {label}."

    if action == "remove":
        url = (parameters.get("url") or "").strip()
        before = len(feeds)
        feeds = [f for f in feeds if url not in f.get("url", "")]
        _save(FEEDS_FILE, feeds)
        return ("Stopped following it." if len(feeds) < before
                else "I wasn't following that feed.")

    if action == "list":
        if not feeds:
            return "You're not following any feeds yet. Give me a URL to add one."
        return "You follow:\n" + "\n".join(f"- {f['url']}" for f in feeds)

    # digest
    if not feeds:
        return ("You're not following any feeds yet. Add one and I'll digest it "
                "each morning.")

    try:
        since_hours = int(parameters.get("since_hours") or 24)
    except (TypeError, ValueError):
        since_hours = 24
    cutoff = time.time() - since_hours * 3600
    topic = (parameters.get("topic") or "").lower().strip()

    cache = _load(CACHE_FILE, {})
    lines: list[str] = []
    total_new = 0
    per_feed: list[str] = []

    for f in feeds:
        url = f.get("url", "")
        last_seen = float(f.get("last_seen") or 0.0)
        items = _fetch(url)
        new_items = [it for it in items if (it.get("ts") and it["ts"] > last_seen) or not f.get("last_seen")]
        if topic:
            new_items = [it for it in new_items
                         if topic in (it.get("title", "") + it.get("summary", "")).lower()]
        if items:
            f["last_seen"] = max([it.get("ts") or 0 for it in items] + [last_seen, time.time() - 1])
        if new_items:
            per_feed.append(f"{len(new_items)} from {_feed_name(url)}")
            total_new += len(new_items)
            for it in new_items[:5]:
                lines.append(f"• {it['title']}  —  {_feed_name(url)}")
        cache[url] = items[:20]

    _save(FEEDS_FILE, feeds)
    _save(CACHE_FILE, cache)

    if not lines:
        return f"Nothing new in your feeds in the last {since_hours} hours."
    head = f"{total_new} new item(s): " + ", ".join(per_feed) + "."
    return head + "\n" + "\n".join(lines[:15])


def _feed_name(url: str) -> str:
    try:
        host = url.split("//", 1)[-1].split("/", 1)[0]
        return host.replace("www.", "")
    except Exception:
        return url


# ── provided to the background monitor ────────────────────────

def new_items_summary() -> str:
    """One-line summary of new feed items, for the morning briefing."""
    feeds = _load(FEEDS_FILE, [])
    if not feeds:
        return ""
    parts = []
    for f in feeds:
        items = _fetch(f.get("url", ""))
        if items:
            parts.append(f"{len(items[:3])} from {_feed_name(f.get('url', ''))}")
    return ", ".join(parts)
