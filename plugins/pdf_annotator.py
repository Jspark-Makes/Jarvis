"""
JARVIS plugin — PDF annotator (bidirectional document review).

document_review reads a document and lays out findings. This writes back: it
highlights, comments on, and strikes text inside the PDF, producing a new file
(or overwriting, with a backup).

WHAT IT DOES
    Given a PDF path and a plain-language instruction, it:
      1. makes a backup copy automatically,
      2. finds the target text on the page,
      3. applies a highlight / comment / strikeout annotation,
      4. saves the annotated PDF.

UNDO = RESTORE THE BACKUP
    Every annotation registers an undo entry that copies the backup back over the
    file. Overwriting a PDF is destructive, so the backup is the safety net — same
    "remember how to reverse it" pattern the rest of the app uses.

NEEDS PyMuPDF
    `pip install PyMuPDF`. Declared in PLUGIN['requires'], so the loader reports a
    clean "install: pip install PyMuPDF" instead of a stack trace if it is missing.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

PLUGIN = {
    "name": "pdf_annotator",
    "description": (
        "Highlights, strikes through, or comments on text inside a PDF file, "
        "saving an annotated copy. Use for: 'highlight the important parts of "
        "this PDF', 'strike out the old price', 'add a note near the signature "
        "line', 'annotate this contract', 'mark the deadline in yellow'. Use this "
        "— not document_review — when the user wants CHANGES written into the PDF."
    ),
    "requires": ["PyMuPDF>=1.23"],
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "path": {
                "type": "STRING",
                "description": "Path to the PDF file to annotate.",
            },
            "instruction": {
                "type": "STRING",
                "description": (
                    "What to do, in the user's words — e.g. 'highlight every "
                    "mention of January', 'strike out line 4', 'comment \"check "
                    "this\" on the total'. "
                ),
            },
            "target": {
                "type": "STRING",
                "description": (
                    "The exact text to act on. If omitted, taken from the "
                    "instruction."
                ),
            },
            "mode": {
                "type": "STRING",
                "enum": ["highlight", "strikeout", "comment"],
                "description": "The annotation type. Default 'highlight'.",
            },
            "comment": {
                "type": "STRING",
                "description": "Text for the comment, when mode is 'comment'.",
            },
            "overwrite": {
                "type": "BOOLEAN",
                "description": (
                    "true to modify the file in place (a backup is made); false to "
                    "write a new *_annotated.pdf beside it. Default false."
                ),
            },
        },
        "required": ["path"],
    },
}

# fitz annotation type codes
_HIGHLIGHT = 8
_STRIKEOUT = 11


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(msg)
        except Exception:
            pass


def _resolve(path_str: str) -> Path | None:
    try:
        p = Path(path_str).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        return p if p.exists() else None
    except Exception:
        return None


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        import fitz  # PyMuPDF
    except Exception:
        return ("Annotating PDFs needs PyMuPDF. Install it with: pip install PyMuPDF")

    p = _resolve((parameters.get("path") or "").strip())
    if not p:
        return "I couldn't find that PDF. Give me the full path."
    if p.suffix.lower() != ".pdf":
        return "That file isn't a PDF."

    mode = (parameters.get("mode") or "highlight").lower()
    target = (parameters.get("target") or "").strip()
    if not target:
        # Best effort: the first quoted phrase in the instruction.
        instruction = parameters.get("instruction") or ""
        for q in ('"', "'"):
            if q in instruction:
                parts = instruction.split(q)
                if len(parts) >= 3 and parts[1].strip():
                    target = parts[1].strip()
                    break
    if not target:
        return ("Tell me the exact text to mark — e.g. 'highlight \"payment due\"'.")

    comment = (parameters.get("comment") or parameters.get("instruction") or "").strip()

    backup = p.with_suffix(p.suffix + f".bak-{int(time.time())}")
    overwrite = bool(parameters.get("overwrite", False))
    out_path = p if overwrite else p.with_name(p.stem + "_annotated" + p.suffix)

    try:
        if overwrite:
            shutil.copy2(p, backup)
    except Exception as e:
        return f"I couldn't make a safety backup before editing: {e}"

    hits = 0
    try:
        doc = fitz.open(str(p))
        for page in doc:
            rects = page.search_for(target)
            for r in rects:
                hits += 1
                if mode == "strikeout":
                    annot = page.add_strikeout_annot(r)
                    if comment:
                        annot.set_info(content=comment)
                elif mode == "comment":
                    annot = page.add_text_annot(r.tl, comment or "note")
                else:
                    annot = page.add_highlight_annot(r)
                    if comment:
                        annot.set_info(content=comment)
                try:
                    annot.update()
                except Exception:
                    pass
        if hits == 0:
            doc.close()
            if overwrite and backup.exists():
                backup.unlink(missing_ok=True)
            return f"I couldn't find the text '{target}' in that PDF."
        doc.save(str(out_path), incremental=False, encryption=fitz.PDF_ENCRYPT_KEEP)
        doc.close()
    except Exception as e:
        return f"Annotating the PDF failed: {e}"

    # Register undo: restore the original (from backup, or delete the new copy).
    def _undo():
        try:
            if overwrite:
                shutil.copy2(backup, p)
                return "Original PDF restored."
            out_path.unlink(missing_ok=True)
            return "Annotated copy removed."
        except Exception as e:
            return f"Could not undo the annotation: {e}"

    try:
        from core.undo import push_undo
        push_undo(f"annotate PDF '{p.name}'", _undo)
    except Exception:
        pass

    _log(player, f"JARVIS: Annotated {p.name} — {hits} match(es).")
    where = "in place (backup saved)" if overwrite else f"as {out_path.name}"
    return f"Marked {hits} occurrence(s) of '{target}' — saved {where}."
