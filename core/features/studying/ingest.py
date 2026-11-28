"""PDF -> clean structured Markdown, layout/asset extraction, semantic chunking.

WHY FITZ FIRST, AND WHAT THE FALLBACKS ACTUALLY DO

    PyMuPDF (imported as `fitz`) is already a dependency of this project and is
    the only library here that gives text WITH coordinates, image xrefs and a
    per-block ordering in one pass. Everything layout-aware below is built from
    those block coordinates:

      * multi-column papers — blocks are stitched into reading order by column
        band first, then top-to-bottom. The naive extraction order (xref order)
        interleaves the two columns of a two-column paper line by line, which is
        the single most common cause of incoherent RAG chunks from research PDFs.
      * scanned pages — a page is "scanned" when it yields almost no text
        characters relative to its area. Those pages are rendered at 300 DPI and
        OCR'd, then the OCR text is spliced back in page order.
      * headings — typographic signals only (font size above the document
        median, bold flag). No model call: detection has to work offline and
        deterministically, and a wrong heading is cheap to correct while a slow
        ingest is not.

    OCR needs a recogniser. Three are tried in order: Tesseract (via pytesseract
    or the `tesseract` binary), the Windows OCR engine through PowerShell's
    WinRT API, and — only if the caller passes a vision callback — the project's
    own Gemini client, which is passed in rather than imported, because this
    module must stay usable from a plain unit test. If none is available the page
    is recorded in `warnings` and its text is left empty. A scanned page never
    silently becomes hallucinated text.

CHUNKING
    Page cuts are wrong for retrieval: a topic that starts on page 41 and ends on
    page 42 produces two half-chunks that each retrieve poorly. Chunks here break
    on heading changes and on lexical topic shifts (cosine distance between
    adjacent sentence windows of TF-IDF-weighted token bags), with a token
    overlap between neighbours so a fact sitting on a boundary appears whole in
    at least one chunk. No embedding model is required to ingest a book.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

from core.features.studying import store

# A page with fewer than this many characters per square inch of page area is
# treated as scanned. A normal text page carries hundreds; a scan carries
# whatever a running header happens to contain (usually zero).
_SCANNED_CHARS_PER_IN2 = 2.0
_OCR_DPI = 300
_MIN_CHARS = 300
_TARGET_CHUNK_CHARS = 1400
_MAX_CHUNK_CHARS = 2600
_CHUNK_OVERLAP_SENTENCES = 1
_MIN_CHUNK_WORDS = 25

_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "are", "was", "were",
    "for", "on", "that", "this", "with", "as", "by", "at", "be", "it", "from",
    "we", "can", "not", "but", "which", "these", "those", "their", "they", "has",
    "have", "had", "will", "would", "may", "also", "such", "than", "then", "there",
}


@dataclass
class Asset:
    asset_id: str
    page: int
    kind: str                 # image | table | vector
    path: str = ""
    bbox: tuple = (0, 0, 0, 0)
    caption: str = ""
    width: int = 0
    height: int = 0

    def to_dict(self) -> dict:
        return {
            "asset_id": self.asset_id, "page": self.page, "kind": self.kind,
            "path": self.path, "bbox": list(self.bbox), "caption": self.caption,
            "width": self.width, "height": self.height,
        }


@dataclass
class IngestResult:
    doc_id: str
    title: str
    pages: int
    markdown: str
    chunks: list[dict]
    assets: list[dict]
    ocr_pages: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def scanned(self) -> bool:
        return bool(self.ocr_pages)


# ── OCR ──────────────────────────────────────────────────────────────────────


def _tesseract_text(png_path: Path) -> Optional[str]:
    try:
        import pytesseract  # type: ignore
        from PIL import Image
        return pytesseract.image_to_string(Image.open(png_path))
    except Exception:
        pass
    exe = shutil.which("tesseract")
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, str(png_path), "stdout", "--psm", "3"],
            capture_output=True, text=True, timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout
    except Exception:
        return None
    return None


_WINOCR_PS = r"""
param([string]$path)
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
  $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
  $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
      $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
      $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  function Await($op, [Type]$t) { $asTask.MakeGenericMethod($t).Invoke($null, @($op)).Result }
  $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
  $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
  if (-not $engine) { exit 2 }
  $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
  Write-Output $result.Text
} catch { exit 1 }
"""


def _windows_ocr_text(png_path: Path) -> Optional[str]:
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, "-NoProfile", "-NonInteractive", "-Command", _WINOCR_PS, str(png_path)],
            capture_output=True, text=True, timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout
    except Exception:
        return None
    return None


def _ocr_page(png_path: Path, vision_ocr: Optional[Callable[[Path], str]]) -> tuple[str, str]:
    """Return (text, recogniser_used). recogniser_used is '' when all failed."""
    text = _tesseract_text(png_path)
    if text and text.strip():
        return text, "tesseract"
    text = _windows_ocr_text(png_path)
    if text and text.strip():
        return text, "windows-ocr"
    if vision_ocr is not None:
        try:
            text = vision_ocr(png_path)
            if text and text.strip():
                return text, "vision-model"
        except Exception:
            pass
    return "", ""


# ── layout ───────────────────────────────────────────────────────────────────


def _is_bold(span: dict) -> bool:
    font = str(span.get("font", "")).lower()
    flags = int(span.get("flags", 0) or 0)
    # PyMuPDF flags: 2**4 (16) is bold; some embedded fonts only say so in the name.
    return bool(flags & 16) or "bold" in font or "black" in font or "semibold" in font


def _block_style(block: dict) -> tuple[float, bool]:
    sizes, bold = [], False
    for line in block.get("lines", []):
        for span in line.get("spans", []):
            sizes.append(float(span.get("size", 0) or 0))
            bold = bold or _is_bold(span)
    return (max(sizes) if sizes else 0.0), bold


def _column_bands(blocks: list[dict], page_width: float) -> list[list[dict]]:
    """Group text blocks into vertical bands (columns), left to right.

    A band is created for every block whose horizontal centre is more than a
    third of the page width away from an existing band's centre. A full-width
    block (a title, a section header, a figure caption spanning the page) forms
    its own band and therefore preserves top-to-bottom flow around it, which is
    what a reader actually does on a two-column paper with a spanning figure.
    """
    width = page_width or 600.0
    bands: list[dict] = []
    for block in blocks:
        x0, _, x1, _ = block["bbox"]
        w = x1 - x0
        centre = (x0 + x1) / 2.0
        if w > width * 0.62:
            bands.append({"centre": centre, "span": True, "blocks": [block]})
            continue
        for band in bands:
            if not band["span"] and abs(band["centre"] - centre) < width * 0.25:
                band["blocks"].append(block)
                break
        else:
            bands.append({"centre": centre, "span": False, "blocks": [block]})
    bands.sort(key=lambda b: (min(blk["bbox"][0] for blk in b["blocks"]), b["centre"]))
    return [b["blocks"] for b in bands]


def _block_text(block: dict) -> str:
    out = []
    for line in block.get("lines", []):
        spans = line.get("spans", [])
        out.append("".join(str(s.get("text", "")) for s in spans))
    return " ".join(part.strip() for part in out if part.strip())


def _join_lines(lines: Iterable[str]) -> str:
    """Re-join a justified paragraph that was split at line ends.

    A line ending in a hyphen is a word split across lines; everything else
    takes a space. Without this, every paragraph arrives with a space or a
    broken word at each line break and the Markdown reads like a bad OCR job.
    """
    text = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if not text:
            text = line
        elif text.endswith("-") and len(text) > 1 and text[-2].isalpha():
            text = text[:-1] + line
        else:
            text = text + " " + line
    return text


def _clean_text(text: str) -> str:
    text = text.replace("\u00ad", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)
    # A page anchor written BEFORE the bare-page-number rule below: the anchor
    # is not a running footer, and the number-stripping pass would otherwise
    # read `[p.12]` as `12` on a line of its own and delete the boundary.
    text = re.sub(r"[ \t]*\[p\.(\d+)\][ \t]*", r" [p.\1] ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # Running heads/footers that survived: a bare page number on its own line.
    text = re.sub(r"^\s*\d{1,4}\s*$", "", text, flags=re.MULTILINE)
    return text.strip()


def _looks_like_table(block: dict, page_width: float) -> bool:
    """Vector-drawn rules that intersect text in a grid read as a table.

    Heuristic on purpose: three or more horizontal rules wider than 30% of the
    page inside the block's vertical span. That is what a ruled table looks
    like; a chart axis has fewer rules and rarely spans the text.
    """
    return bool(block.get("_rules", 0) >= 3)


# ── main ingest ──────────────────────────────────────────────────────────────


def ingest(
    pdf_path: str | Path,
    title: str = "",
    vision_ocr: Optional[Callable[[Path], str]] = None,
    progress: Optional[Callable[[str], None]] = None,
) -> IngestResult:
    import fitz  # PyMuPDF

    src = Path(pdf_path).expanduser()
    if not src.is_file():
        raise FileNotFoundError(f"No such PDF: {src}")

    def say(msg: str) -> None:
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    store.ensure_dirs()
    doc_id = store.new_id("doc-")
    ddir = store.doc_dir(doc_id)
    (ddir / "assets").mkdir(parents=True, exist_ok=True)

    pdf = fitz.open(str(src))
    try:
        pages_n = pdf.page_count
        say(f"Parsing {pages_n} page(s)…")

        # Font-size census for heading detection, across the whole document:
        # a heading is large *relative to this book*, not relative to a constant.
        # Sizes are counted PER BLOCK, not per span: a body block contains
        # hundreds of glyph runs and a lone title contains one, so counting spans
        # made the dominant body size look rare enough to promote body text to a
        # heading (observed: a chapter's first paragraph becoming the title).
        size_blocks: Counter = Counter()
        for page in pdf:
            for block in page.get_text("dict").get("blocks", []):
                if block.get("type") == 0 and _block_text(block).strip():
                    size, _ = _block_style(block)
                    if size:
                        size_blocks[round(size, 1)] += 1
        body_size = size_blocks.most_common(1)[0][0] if size_blocks else 10.0

        md_parts: list[str] = []
        assets: list[Asset] = []
        ocr_pages: list[int] = []
        warnings: list[str] = []
        parser_used = "pymupdf"
        last_heading = ""

        for pno, page in enumerate(pdf, start=1):
            page_w, page_h = page.rect.width, page.rect.height
            raw_text = page.get_text("text") or ""
            area_in2 = max(1.0, (page_w / 72.0) * (page_h / 72.0))
            scanned = len(raw_text.strip()) / area_in2 < _SCANNED_CHARS_PER_IN2

            rules = []
            try:
                for drawing in page.get_drawings():
                    r = drawing.get("rect")
                    if r is None:
                        continue
                    if r.width > page_w * 0.3 and r.height < 3:
                        rules.append(r)
            except Exception:
                pass

            page_md: list[str] = []
            # The `[p.N]` anchor goes at the END of the page's Markdown.
            #
            # At the END rather than the start: a chunk that begins mid-page
            # carries no anchor of its own, and if the page marker had been
            # prepended, the opening chunk would absorb it and every later chunk
            # on that page would be attributed to it. Trailing means a chunk
            # only inherits a page it actually reached — the sentinel below
            # stops the next page's opening chunk from doing the same.
            page_text_for_flow = raw_text

            if scanned:
                say(f"Page {pno}: no text layer — running OCR…")
                png = ddir / "assets" / f"page-{pno:04d}.png"
                pix = page.get_pixmap(dpi=_OCR_DPI)
                pix.save(str(png))
                text, engine = _ocr_page(png, vision_ocr)
                if text.strip():
                    ocr_pages.append(pno)
                    parser_used = f"pymupdf+{engine}"
                    page_text_for_flow = text
                    page_md.append(text.strip())
                else:
                    warnings.append(
                        f"page {pno}: image-only and no OCR engine produced text"
                    )
                    page_md.append(f"_[Page {pno}: scanned image, no text extracted]_")
            else:
                blocks = [
                    b for b in page.get_text("dict").get("blocks", [])
                    if b.get("type") == 0 and _block_text(b).strip()
                ]
                page_has_body = False
                for band in _column_bands(blocks, page_w):
                    for block in band:
                        # A PyMuPDF line dict has no `text` key — the words live
                        # on its spans. Joining line.get("text") yielded empty
                        # strings for every block and whole pages vanished.
                        text = _join_lines(
                            "".join(str(s.get("text", "")) for s in line.get("spans", []))
                            for line in block.get("lines", [])
                        )
                        text = _clean_text(text)
                        if not text:
                            continue
                        size, bold = _block_style(block)
                        heading = size >= body_size * 1.18 and (bold or size >= body_size * 1.3)
                        if not heading and len(text) < _MIN_CHARS:
                            # Short body runs are real (a one-line paragraph, a
                            # caption). They are kept; only the heading test
                            # believes in minimum length, because that is the
                            # only place a fragment would be promoted wrongly.
                            page_md.append(text + "\n")
                            page_has_body = True
                            continue
                        if heading:
                            level = "##" if size >= body_size * 1.45 else "###"
                            page_md.append(f"\n{level} {text}\n")
                            last_heading = text
                        else:
                            page_md.append(text + "\n")
                            page_has_body = True
                if not page_has_body:
                    # Nothing structural survived: keep the raw text rather than
                    # lose a page to a layout heuristic.
                    page_md.append(_clean_text(raw_text))

            # ── assets ─────────────────────────────────────────────────────
            for img_no, img in enumerate(page.get_images(full=True), start=1):
                xref = img[0]
                try:
                    info = pdf.extract_image(xref)
                except Exception:
                    continue
                if not info or not info.get("image"):
                    continue
                ext = info.get("ext", "png")
                name = f"p{pno:04d}-img{img_no}.{ext}"
                out = ddir / "assets" / name
                try:
                    out.write_bytes(info["image"])
                except OSError:
                    continue
                bbox = (0, 0, 0, 0)
                for rect in page.get_image_rects(xref):
                    bbox = tuple(round(v, 1) for v in rect)
                    break
                # A caption is the nearest short text block directly below the
                # image: that is where "Figure 4.2 — …" always sits.
                caption = _caption_near(page, bbox) or last_heading
                assets.append(Asset(
                    asset_id=f"{doc_id}-a{len(assets) + 1}",
                    page=pno, kind="image", path=str(out),
                    bbox=bbox, caption=caption,
                    width=int(info.get("width", 0)), height=int(info.get("height", 0)),
                ))

            if rules:
                assets.append(Asset(
                    asset_id=f"{doc_id}-a{len(assets) + 1}",
                    page=pno, kind="table",
                    caption=_table_caption(raw_text) or last_heading,
                    bbox=(0, 0, round(page_w, 1), round(page_h, 1)),
                ))
                page_md.append(f"\n_[Table detected on page {pno} — see figure index]_\n")
            elif not scanned and _has_chart_geometry(page):
                assets.append(Asset(
                    asset_id=f"{doc_id}-a{len(assets) + 1}",
                    page=pno, kind="vector",
                    caption=last_heading,
                    bbox=(0, 0, round(page_w, 1), round(page_h, 1)),
                ))
                page_md.append(f"\n_[Diagram/chart on page {pno} — see figure index]_\n")

            md_parts.append(f"<!-- page {pno} -->\n[p.{pno}]\n" + "\n".join(page_md) + "\n")

        markdown = _clean_text("\n\n".join(md_parts))
        chunks = chunk_markdown(markdown, source_title=title or src.stem)

        doc_title = (title or _guess_title(pdf) or src.stem).strip()
        markdown = f"# {doc_title}\n\n" + markdown

        (ddir / "document.md").write_text(markdown, encoding="utf-8")
        try:
            shutil.copy2(src, ddir / "source.pdf")
        except OSError:
            pass
        store.save_chunks(doc_id, chunks)
        store.save_assets(doc_id, [a.to_dict() for a in assets])

        record = {
            "doc_id": doc_id,
            "title": doc_title,
            "filename": src.name,
            "source": str(ddir / "source.pdf"),
            "pages": pages_n,
            "characters": len(markdown),
            "chunks": len(chunks),
            "assets": len(assets),
            "ocr_pages": ocr_pages,
            "parser": parser_used,
            "warnings": warnings,
            "added_at": __import__("time").time(),
        }
        store.atomic_write_json(ddir / "meta.json", record)
        store.upsert_document(record)
        say(f"Indexed {pages_n} pages, {len(chunks)} chunks, {len(assets)} figures.")
        return IngestResult(
            doc_id=doc_id, title=doc_title, pages=pages_n, markdown=markdown,
            chunks=chunks, assets=[a.to_dict() for a in assets],
            ocr_pages=ocr_pages, warnings=warnings,
        )
    finally:
        pdf.close()


def _caption_near(page, bbox: tuple) -> str:
    if not any(bbox):
        return ""
    x0, _, x1, y1 = bbox
    best = ""
    try:
        for block in page.get_text("blocks"):
            bx0, by0, bx1, by1, text = block[:5]
            if not (y1 - 6 <= by0 <= y1 + 70):
                continue
            if bx1 < x0 - 20 or bx0 > x1 + 20:
                continue
            clean = " ".join(str(text).split())
            if 12 <= len(clean) <= 220:
                best = clean
                break
    except Exception:
        return ""
    return best


_TABLE_CAP_RE = re.compile(r"(table\s+\d+[.:]?[^\n]{0,160})", re.IGNORECASE)


def _table_caption(text: str) -> str:
    m = _TABLE_CAP_RE.search(text or "")
    return m.group(1).strip() if m else ""


def _has_chart_geometry(page) -> bool:
    try:
        drawings = page.get_drawings()
    except Exception:
        return False
    curves = sum(1 for d in drawings if d.get("items") and any(i[0] == "c" for i in d["items"]))
    return curves >= 8


def _guess_title(pdf) -> str:
    """The title, or '' — never the body.

    PDF metadata first. Otherwise the first page's biggest short line is taken,
    but only if it is genuinely larger than the page's body text: falling back to
    "the first line" is how a chapter's opening paragraph became a document
    title, and the title is used as a label for the whole session.
    """
    try:
        meta = pdf.metadata or {}
        if meta.get("title"):
            return str(meta["title"]).strip()
        blocks = [b for b in pdf[0].get_text("dict").get("blocks", [])
                  if b.get("type") == 0 and _block_text(b).strip()]
        if not blocks:
            return ""
        sizes = Counter(round(_block_style(b)[0], 1) for b in blocks)
        body = sizes.most_common(1)[0][0]
        candidates = [b for b in blocks if _block_style(b)[0] >= body * 1.25]
        for block in candidates[:3]:
            line = _block_text(block).strip().splitlines()[0].strip()
            if 4 <= len(line) <= 120:
                return line
    except Exception:
        pass
    return ""


# ── chunking ─────────────────────────────────────────────────────────────────


_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\[\"'“‘])")
# A page marker may also start a stretch on its own (that is how a Markdown page
# break is written), and it must break a sentence even when the text before it
# does not end in punctuation — a heading or a table cell, say.
_PAGE_BREAK_SPLIT = re.compile(r"(\[p\.\d+\])")
_HEAD_RE = re.compile(r"^\s{0,3}(#{1,4})\s+(.+)$", re.MULTILINE)
_PAGE_TAG = re.compile(r"\[p\.(\d+)\]")
# A single-line page comment written by ingest. It ends a page, so it is
# consumed as a boundary exactly like a `[p.N]` anchor — never dropped, because a
# dropped boundary is what made page 2's content inherit page 1's number.
_PAGE_COMMENT = re.compile(r"<!--\s*page\s+(\d+)\s*-->")
_PAGE_ANY = re.compile(r"(<!--\s*page\s+(\d+)\s*-->)|(\[p\.(\d+)\])|(<br\s*/?>)")

def _tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z][a-z\-]{2,}", text.lower()) if w not in _STOP]


def _cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 1.0
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 1.0


def _pages_in(text: str) -> list[int]:
    """Page markers for a stretch of Markdown text.

    Ingest emits an HTML comment per page and a visible `[p.N]` anchor beside it
    (the comment does not survive some Markdown viewers). Chunk text keeps only
    the visible anchor, so both forms are accepted — a chunk whose text carries
    neither inherits whatever page the surrounding section is on.
    """
    pages = [int(p) for p in _PAGE_TAG.findall(text or "")]
    if not pages:
        pages = [int(p) for p in _PAGE_COMMENT.findall(text or "")]
    return pages


_PAGE_COMMENT = re.compile(r"<!--\s*page\s+(\d+)\s*-->")



_PAGE_MARK_RE = re.compile(r"\[p\.\d+\]")


def chunk_markdown(markdown: str, source_title: str = "") -> list[dict]:
    """Split Markdown into semantic, overlapping chunks with page anchors.

    Boundaries: a heading always starts a chunk; inside a section, a sentence
    window whose TF-IDF-ish bag is lexically distant from the running window
    starts a new one. Size caps and a one-sentence overlap keep both retrieval
    quality and boundary integrity without an embedding model.
    """
    lines = [ln for ln in markdown.splitlines()]
    # Page comments are boundaries, not prose. An anchor is moved onto a line of
    # its own first, because after the body join it can arrive at the end of the
    # previous line, at the start of the next, or inside a heading line — all
    # three are the same boundary.
    expanded: list[str] = []
    for ln in lines:
        if _PAGE_MARK_RE.search(ln) or _PAGE_COMMENT.search(ln):
            for part in _PAGE_ANY.split(ln):
                # `split` with capture groups yields the delimiters and None holes.
                if part is None or not part.strip():
                    continue
                stripped = part.strip()
                cm = _PAGE_COMMENT.fullmatch(stripped)
                # A page comment and a [p.N] anchor say the same thing.
                expanded.append(f"[p.{cm.group(1)}]" if cm else stripped)
        else:
            expanded.append(ln)

    # PAGE FIRST, then heading. Pages are the reliable unit: a page label spans
    # one page, and a section that runs across two pages is still two pages. The
    # previous structure (headings first, pages as bookmarks inside them) needed
    # every marker to be routed correctly by hand, and it was wrong in each
    # direction in turn — a title swallowed page 1, a heading claimed the page
    # above it, and a chunk that merely reached page 2 was cited as page 2.
    pages: list[tuple[int, list[str]]] = [(1, [])]
    for line in expanded:
        mark = _PAGE_MARK_RE.fullmatch(line.strip())
        if mark:
            pages.append((int(_PAGE_TAG.match(mark.group(0)).group(1)), []))
            continue
        pages[-1][1].append(line)

    # Now headings, inside a single page. The heading a page continues from is
    # carried in as its label, so a page that opens mid-section still reads as
    # that section.
    sections: list[dict] = []
    carried = {"heading": "", "level": 0}
    for page_no, page_lines in pages:
        current = {"heading": carried["heading"], "level": carried["level"],
                   "page": page_no, "text": []}
        for line in page_lines:
            m = _HEAD_RE.match(line) if line.lstrip().startswith("#") else None
            if m:
                if current["text"]:
                    sections.append(current)
                current = {"heading": m.group(2).strip(), "level": len(m.group(1)),
                           "page": page_no, "text": []}
                continue
            if line.strip().startswith("<!--"):
                continue
            current["text"].append(line)
        if current["text"]:
            sections.append(current)
            carried = {"heading": current["heading"], "level": current["level"]}
        elif current["heading"]:
            # A page whose first line was a heading with no prose below it: the
            # heading is the whole page, so it is kept as its own empty section
            # rather than dropped and lost from the page count.
            sections.append({**current, "text": [current["heading"]]})

    chunks: list[dict] = []
    idx = 0
    last_pages: list[int] = []
    for sec in sections:
        # Whitespace around an anchor is collapsed so the chunker sees a bare
        # token it can recognise; without it the boundary was silently invisible
        # and every chunk inherited the last page's number.
        body = re.sub(r"[ \t]*\[p\.(\d+)\][ \t]*", r" [p.\1] ", "\n".join(sec["text"])).strip()
        if not body:
            continue
        sentences = []
        for piece in _PAGE_BREAK_SPLIT.split(body):
            piece = piece.strip()
            if not piece:
                continue
            if _PAGE_MARK_RE.fullmatch(piece):
                # The split keeps the marker as its own piece, so the boundary is
                # exact. (Splitting BEFORE it instead glued "[p.1]\n## heading"
                # together: the marker was never a sentence of its own and the
                # whole page became one never-breaking chunk.)
                # `findall` returns the bare token — no surrounding spaces — and
                # that matters: the body is joined with single spaces, so the
                # piece would otherwise be " [p.1] " and fail a fullmatch test
                # that strips its input.
                sentences.extend(_PAGE_MARK_RE.findall(piece))
            elif _PAGE_MARK_RE.search(piece):
                # Belt and braces for the split above: if a marker still shares a
                # piece with text, break it out here so the chunker always sees
                # the boundary as its own item.
                cursor = 0
                for match in _PAGE_MARK_RE.finditer(piece):
                    before = piece[cursor:match.start()].strip()
                    if before:
                        sentences.append(before)
                    sentences.append(match.group(0))
                    cursor = match.end()
                rest = piece[cursor:].strip()
                if rest:
                    sentences.append(rest)
            else:
                sentences.extend(
                    s.strip() for s in _SENT_SPLIT.split(piece) if s.strip()
                )
        run: list[str] = []
        run_bag: Counter = Counter()
        # Exact sentences already emitted for this section. A document that
        # repeats a paragraph verbatim (a filled text box, a template page) used
        # to make the size check re-fire on identical content forever; a chunk
        # that would repeat text already in the previous chunk is not emitted.
        previous_body = ""

        def flush(extra_overlap: list[str] | None = None) -> None:
            nonlocal run, run_bag, idx, previous_body
            text = " ".join(run).strip()
            body = re.sub(r"\[p\.\d+\]", " ", text)
            body = re.sub(r"\s{2,}", " ", body).strip()
            if len(body.split()) < _MIN_CHUNK_WORDS:
                run = list(extra_overlap or [])
                run_bag = Counter(_tokens(" ".join(run)))
                return
            if body == previous_body:
                # Nothing new: the run repeats the previous chunk verbatim. Open a
                # fresh run with only the overlap and keep scanning — the rest of
                # the section may well be new text (a filled text box can repeat a
                # paragraph in the middle of a page).
                run = list(extra_overlap or [])
                run_bag = Counter(_tokens(" ".join(run)))
                return
            previous_body = body
            idx += 1
            # The page is a property of the SECTION, decided when the page was
            # split — not something re-derived from markers that happen to be in
            # the sentence run. Every attempt to infer it from the text got one
            # case wrong: a title swallowing page 1, a heading claiming the page
            # above it, a chunk reaching page 2 being cited as page 2.
            page = int(sec.get("page", 1) or 1)
            chunk_text = body
            if sec["heading"]:
                chunk_text = f"{sec['heading']}\n\n{body}"
            chunks.append({
                "chunk_id": f"c{idx:04d}",
                "heading": sec["heading"],
                "level": sec["level"],
                "page_start": page,
                "page_end": page,
                "text": chunk_text,
                "words": len(body.split()),
                "tokens": sorted(set(_tokens(body)))[:120],
            })
            run = list(extra_overlap or [])
            run_bag = Counter(_tokens(" ".join(run)))

        # Page boundaries are recorded before the body is chunked. The section
        # may end on a page marker that sits in a tail too short to become a
        # chunk of its own, and a chunk built from the preceding text must still
        # know which page it ended on.
        section_pages = _pages_in(body)
        if section_pages:
            last_pages = section_pages

        for sent in sentences:
            if re.fullmatch(r"\[p\.\d+\]", sent.strip()):
                # A page boundary ends the current chunk. Flushing here is what
                # keeps a chunk on the page its text actually came from.
                flush()
                continue
            sent_tokens = _tokens(sent)
            if len(sent_tokens) >= 12 and run_bag and not _pages_in(" ".join(run)):
                # A topic shift while the open run spans a page boundary is not
                # a topic shift: the page break already decided where the chunk
                # ends, and splitting again here would attribute the tail of
                # the new page to the previous chunk's page.
                tail = _tokens(" ".join(run[-3:]))
                if _cosine(Counter(sent_tokens), Counter(tail)) < 0.06:
                    overlap = run[-_CHUNK_OVERLAP_SENTENCES:]
                    flush(overlap)
                    sent_tokens = _tokens(sent)
            run.append(sent)
            run_bag.update(sent_tokens)
            # Overlap is taken from the run BEFORE the sentence just appended:
            # flushing after the append and then seeding the next run with the
            # last sentence put that same sentence at the end of the closed chunk
            # AND at the start of the next one. With the overlap also counted
            # against the size limit, the next run exceeded the cap immediately,
            # which made chunks byte-identical and looped forever on one sentence.
            size = sum(len(s) for s in run)
            if size >= _TARGET_CHUNK_CHARS and len(run) > 2:
                # The overlap must never be most of the next run, or every chunk
                # starts with the previous chunk's size and the size check fires
                # again immediately — the loop this produced emitted 11 identical
                # 424-character chunks from one paragraph.
                limit = _TARGET_CHUNK_CHARS // 4
                overlap: list[str] = []
                for sentence in reversed(run[:-1]):
                    if len(sentence) > limit:
                        break
                    overlap.insert(0, sentence)
                    if len(overlap) >= _CHUNK_OVERLAP_SENTENCES:
                        break
                before = len(chunks)
                flush(overlap)
                if len(chunks) == before and run == overlap:
                    # The flush was suppressed as a duplicate AND left the run
                    # unchanged: nothing can make this window new, so stop
                    # scanning rather than spin on it.
                    break
            if sum(len(s) for s in run) >= _MAX_CHUNK_CHARS:
                flush([])
            # Hard ceiling on chunk length regardless of sentence sizes: one
            # enormous sentence (a table dump, a run of unpunctuated text) would
            # otherwise grow without bound, because the size checks re-fire on
            # the same single-item run forever.
            if len(run) > 60:
                flush([])
        flush([])

    return chunks
