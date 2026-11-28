"""Studying Mode — document ingestion, tutoring, diagrams and session control.

The package is split so each layer can be tested and reasoned about on its own:

    store        on-disk layout (data/studying/<doc_id>/...)
    ingest       PDF -> Markdown, layout/asset catalog, semantic chunking
    index        retrieval over the chunk index (no embeddings required)
    tutor        Socratic engine, difficulty, citations, gap tracker, quiz/flashcards
    diagrams     Mermaid compiler, LaTeX, SVG sanitation, interactive figure steps
    tools        the tool surface the model calls (registered in the dispatcher)

Nothing here imports Qt or the live session. `player` is passed in by callers —
the same convention every action in this project uses — so the package can be
drilled from a plain unit test as well as from JarvisLive.
"""

from __future__ import annotations

from core.features.studying import store  # noqa: F401

__all__ = ["store"]
