"""Retrieval over the chunk index — no embedding model, no API call.

The chunks carry a distilled token bag (see ingest.chunk_markdown). Scoring is
BM25 over those bags plus an exact-phrase bonus and a phrase-proximity bonus, so
"what does the author say about entropy and time" surfaces the passage where the
two words sit close together rather than any passage mentioning either. That
proximity term is what a pure bag-of-words index misses and what makes Socratic
follow-ups ("go back to the part about entropy") land on the right paragraph.

Figures are searched through their captions and their page, so "the diagram on
page 42" and "the pipeline figure" both resolve to a catalogued asset.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Optional

from core.features.studying import store

_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "are", "was", "were",
    "for", "on", "that", "this", "with", "as", "by", "at", "be", "it", "from",
    "we", "can", "not", "but", "which", "these", "those", "their", "they", "has",
    "have", "how", "why", "what", "when", "where", "who", "does", "did", "explain",
}


def _norm_terms(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9][a-z0-9\-']{1,}", (text or "").lower())
    return [w for w in words if w not in _STOP]


def _proximity(text: str, terms: list[str], window: int = 12) -> float:
    """1.0 when every query term appears inside one window of `window` words."""
    if len(terms) < 2:
        return 0.0
    words = _norm_terms(text)
    best = 0
    for i in range(len(words)):
        sl = words[i:i + window]
        hit = sum(1 for t in terms if t in sl)
        best = max(best, hit)
    return best / len(terms)


def search(doc_id: str, query: str, k: int = 4,
           min_page: int = 0, max_page: int = 0) -> list[dict]:
    chunks = store.load_chunks(doc_id)
    if not chunks:
        return []
    terms = _norm_terms(query)
    if not terms:
        return chunks[:k]

    n = len(chunks)
    df = Counter()
    for ch in chunks:
        bag = set(_token_singular(t) for t in ch.get("tokens", []))
        for term in set(terms):
            if term in bag or any(term in t for t in bag):
                df[term] += 1

    avg_len = sum(ch.get("words", 1) for ch in chunks) / n
    k1, b = 1.4, 0.75
    scored: list[tuple[float, dict]] = []
    for ch in chunks:
        if min_page and ch.get("page_end", 0) and ch["page_end"] < min_page:
            continue
        if max_page and ch.get("page_start", 0) > max_page:
            continue
        bag = Counter(ch.get("tokens", []))
        text_l = ch.get("text", "").lower()
        dl = ch.get("words", 1) or 1
        score = 0.0
        for term in set(terms):
            tf = bag.get(term, 0)
            if not tf:
                # Partial stems: "photo" should find "photosynthesis".
                tf = sum(v for t, v in bag.items() if t.startswith(term) or term.startswith(t))
            if not tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            score += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / avg_len))
        score += 2.0 * _proximity(text_l, terms)
        phrase = " ".join(terms)
        if phrase in text_l:
            score += 3.0
        if score > 0:
            scored.append((score, ch))

    scored.sort(key=lambda p: p[0], reverse=True)
    out = []
    for score, ch in scored[:k]:
        item = dict(ch)
        item["score"] = round(score, 3)
        out.append(item)
    return out


def _token_singular(term: str) -> str:
    return term[:-1] if len(term) > 4 and term.endswith("s") else term


def find_figures(doc_id: str, query: str = "", page: int = 0) -> list[dict]:
    assets = store.load_assets(doc_id)
    if page:
        hits = [a for a in assets if int(a.get("page", 0)) == page]
        if hits:
            return hits
    terms = _norm_terms(query)
    if not terms:
        return assets[page:] if page else assets
    out = []
    for asset in assets:
        caption = str(asset.get("caption", "")).lower()
        score = sum(1 for t in terms if t in caption)
        if score:
            out.append({**asset, "score": score})
    out.sort(key=lambda a: a.get("score", 0), reverse=True)
    return out


def get_chunk(doc_id: str, chunk_id: str) -> Optional[dict]:
    for ch in store.load_chunks(doc_id):
        if ch["chunk_id"] == chunk_id:
            return ch
    return None


def chunk_at_page(doc_id: str, page: int) -> Optional[dict]:
    """First chunk that STARTS on this page (what "page 41" means to a reader)."""
    for ch in store.load_chunks(doc_id):
        if int(ch.get("page_start", 0)) == page:
            return ch
    for ch in store.load_chunks(doc_id):
        if int(ch.get("page_start", 0)) <= page <= int(ch.get("page_end", 0)):
            return ch
    return None


def outline(doc_id: str) -> list[dict]:
    return [
        {
            "chunk_id": c["chunk_id"],
            "heading": c.get("heading", ""),
            "level": c.get("level", 0),
            "page": c.get("page_start", 0),
            "words": c.get("words", 0),
        }
        for c in store.load_chunks(doc_id)
        if c.get("heading") and c.get("level", 0) <= 2
    ]
