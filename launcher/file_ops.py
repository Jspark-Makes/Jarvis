from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

IMAGE_FORMATS = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG",
                 "webp": "WEBP", "bmp": "BMP"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
MEDIA_EXTENSIONS = {".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac",
                    ".mp4", ".mkv", ".mov", ".avi", ".webm"}
DOCUMENT_EXTENSIONS = {".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt",
                       ".md", ".csv", ".xls", ".xlsx", ".ppt", ".pptx"}


def unique_output(source: Path, suffix: str, extension: str) -> Path:
    """Choose a sibling output path without replacing an existing file."""
    candidate = source.with_name(f"{source.stem}_{suffix}.{extension.lstrip('.')}" )
    index = 2
    while candidate.exists():
        candidate = source.with_name(
            f"{source.stem}_{suffix}_{index}.{extension.lstrip('.')}"
        )
        index += 1
    return candidate


def available_formats(paths: list[str]) -> list[str]:
    if paths and all(Path(p).suffix.lower() in IMAGE_EXTENSIONS for p in paths):
        return list(IMAGE_FORMATS)
    if paths and all(Path(p).suffix.lower() in MEDIA_EXTENSIONS for p in paths) and shutil.which("ffmpeg"):
        return ["mp3", "wav", "mp4", "webm", "mkv"]
    if paths and all(Path(p).suffix.lower() in DOCUMENT_EXTENSIONS for p in paths):
        if shutil.which("soffice") or shutil.which("libreoffice"):
            return ["pdf", "docx", "odt", "rtf", "txt", "html"]
        if all(Path(p).suffix.lower() == ".pdf" for p in paths) and \
                (importlib.util.find_spec("pypdf") or importlib.util.find_spec("PyPDF2")
                 or importlib.util.find_spec("pdfplumber")):
            return ["txt"]
    return []


def convert_files(paths: list[str], output_format: str,
                  progress: Callable[[int, int, str], None] | None = None,
                  cancelled: Callable[[], bool] | None = None) -> list[str]:
    """Convert selected files to sibling outputs; originals are never changed."""
    fmt = output_format.strip().lower().lstrip(".")
    if not paths:
        raise ValueError("Select at least one file.")
    results: list[str] = []
    for index, raw_path in enumerate(paths, 1):
        if cancelled and cancelled():
            break
        source = Path(raw_path).expanduser().resolve(strict=True)
        if not source.is_file():
            raise ValueError(f"Not a file: {source.name}")
        if source.suffix.lower() in IMAGE_EXTENSIONS:
            if fmt not in IMAGE_FORMATS:
                raise ValueError(f"Unsupported image output format: {fmt}")
            if importlib.util.find_spec("PIL") is None:
                raise RuntimeError("Image conversion is unavailable because Pillow is missing.")
            from PIL import Image
            destination = unique_output(source, "converted", fmt)
            with Image.open(source) as image:
                if fmt in {"jpg", "jpeg"}:
                    if image.mode not in ("RGB", "L"):
                        image = image.convert("RGB")
                image.save(destination, format=IMAGE_FORMATS[fmt])
        elif source.suffix.lower() in DOCUMENT_EXTENSIONS:
            destination = _convert_document(source, fmt)
        elif shutil.which("ffmpeg") and source.suffix.lower() in MEDIA_EXTENSIONS:
            allowed = {"mp3", "wav", "mp4", "webm", "mkv"}
            if fmt not in allowed:
                raise ValueError(f"Unsupported media output format: {fmt}")
            destination = unique_output(source, "converted", fmt)
            command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                       "-i", str(source), "-n", str(destination)]
            process = subprocess.Popen(command, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE, text=True)
            try:
                import time
                started = time.monotonic()
                while process.poll() is None:
                    if cancelled and cancelled():
                        process.kill()
                        process.wait()
                        destination.unlink(missing_ok=True)
                        break
                    if time.monotonic() - started > 300:
                        process.kill()
                        process.wait()
                        destination.unlink(missing_ok=True)
                        raise TimeoutError(f"Conversion timed out for {source.name}.")
                    time.sleep(.1)
                if cancelled and cancelled():
                    break
                error_text = process.stderr.read()[-500:] if process.stderr else ""
                if process.returncode:
                    destination.unlink(missing_ok=True)
                    raise RuntimeError(error_text or f"Could not convert {source.name}.")
            finally:
                if process.stderr:
                    process.stderr.close()
        else:
            raise ValueError(f"Unsupported file or unavailable converter: {source.name}")
        results.append(str(destination))
        if progress:
            progress(index, len(paths), source.name)
    return results


def _convert_document(source: Path, fmt: str) -> Path:
    converter = shutil.which("soffice") or shutil.which("libreoffice")
    if converter and fmt in {"pdf", "docx", "odt", "rtf", "txt", "html"}:
        destination = unique_output(source, "converted", fmt)
        with tempfile.TemporaryDirectory(prefix="jarvis-convert-") as tmp:
            completed = subprocess.run(
                [converter, "--headless", "--convert-to", fmt,
                 "--outdir", tmp, str(source)], capture_output=True, text=True,
                timeout=120, check=False)
            generated = Path(tmp) / f"{source.stem}.{fmt}"
            if completed.returncode or not generated.is_file():
                raise RuntimeError((completed.stderr or completed.stdout).strip()[-500:]
                                   or f"No {fmt.upper()} output was produced.")
            shutil.move(str(generated), str(destination))
        return destination
    if source.suffix.lower() == ".pdf" and fmt == "txt":
        text = ""
        try:
            import pdfplumber
            with pdfplumber.open(source) as document:
                text = "\n\n".join(page.extract_text() or "" for page in document.pages)
        except ImportError:
            try:
                from pypdf import PdfReader
            except ImportError:
                from PyPDF2 import PdfReader
            text = "\n\n".join(page.extract_text() or "" for page in PdfReader(str(source)).pages)
        if not text.strip():
            raise RuntimeError("No selectable text found; scanned PDFs need OCR support.")
        destination = unique_output(source, "converted", "txt")
        destination.write_text(text, encoding="utf-8")
        return destination
    raise ValueError(f"No installed document converter supports {source.suffix} → {fmt}.")


def pdf_tool(paths: list[str], action: str) -> list[str]:
    """PDF utilities activated only when a compatible reader is installed."""
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        try:
            from PyPDF2 import PdfReader, PdfWriter
        except ImportError as exc:
            raise RuntimeError("PDF tools are unavailable: install pypdf to enable them.") from exc
    if action == "merge" and len(paths) < 2:
        raise ValueError("Select at least two PDF files to merge.")
    if action == "extract-text":
        outputs = []
        for raw in paths:
            source = Path(raw).resolve(strict=True)
            if source.suffix.lower() != ".pdf":
                raise ValueError("Text extraction requires PDF files.")
            text = "\n\n".join(page.extract_text() or "" for page in PdfReader(str(source)).pages)
            if not text.strip():
                raise RuntimeError(f"No selectable text found in {source.name}; OCR is not configured.")
            target = unique_output(source, "text", "txt")
            target.write_text(text, encoding="utf-8")
            outputs.append(str(target))
        return outputs
    if action == "merge":
        writer = PdfWriter()
        for raw in paths:
            source = Path(raw).resolve(strict=True)
            if source.suffix.lower() != ".pdf":
                raise ValueError("Only PDF files can be merged.")
            writer.append(str(source))
        target = unique_output(Path(paths[0]).resolve(), "merged", "pdf")
        with target.open("wb") as stream:
            writer.write(stream)
        return [str(target)]
    if action in {"split", "compress"}:
        outputs = []
        for raw in paths:
            source = Path(raw).resolve(strict=True)
            if source.suffix.lower() != ".pdf":
                raise ValueError("This operation requires PDF files.")
            reader = PdfReader(str(source))
            if action == "split":
                for index, page in enumerate(reader.pages, 1):
                    writer = PdfWriter()
                    writer.add_page(page)
                    target = unique_output(source, f"page_{index}", "pdf")
                    with target.open("wb") as stream:
                        writer.write(stream)
                    outputs.append(str(target))
            else:
                writer = PdfWriter()
                for page in reader.pages:
                    writer.add_page(page)
                    try:
                        page.compress_content_streams()
                    except Exception:
                        pass
                target = unique_output(source, "compressed", "pdf")
                with target.open("wb") as stream:
                    writer.write(stream)
                outputs.append(str(target))
        return outputs
    raise ValueError(f"Unsupported PDF operation: {action}")


def media_tool(path: str, action: str, *, start: str = "00:00:00",
               duration: str = "00:00:10",
               cancelled: Callable[[], bool] | None = None) -> str:
    """Run an FFmpeg edit using argument arrays; source files are read-only."""
    ffmpeg = shutil.which("ffmpeg")
    source = Path(path).resolve(strict=True)
    if not ffmpeg or source.suffix.lower() not in MEDIA_EXTENSIONS:
        raise RuntimeError("FFmpeg is unavailable or the selected file is not supported media.")
    extension = source.suffix.lstrip(".").lower()
    output_format = "mp4" if action == "compress" and extension in {"mp4", "mkv", "mov", "avi", "webm"} else \
                    "mp3" if action == "compress" else extension
    target = unique_output(source, action, output_format)
    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-n"]
    if action == "trim":
        import re
        if not re.fullmatch(r"\d{1,3}:\d{2}:\d{2}(?:\.\d+)?", start):
            raise ValueError("Start time must use HH:MM:SS format.")
        if not re.fullmatch(r"\d{1,3}:\d{2}:\d{2}(?:\.\d+)?", duration):
            raise ValueError("Duration must use HH:MM:SS format.")
        command += ["-ss", start]
    command += ["-i", str(source)]
    if action == "trim":
        command += ["-t", duration]
    if action == "compress":
        if source.suffix.lower() in {".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac"}:
            command += ["-b:a", "128k"]
        else:
            command += ["-vf", "scale='min(1280,iw)':-2", "-crf", "28", "-preset", "veryfast"]
    else:
        command += ["-c", "copy"]
    command.append(str(target))
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, text=True)
    try:
        import time
        started = time.monotonic()
        while process.poll() is None:
            if cancelled and cancelled():
                process.kill()
                process.wait()
                target.unlink(missing_ok=True)
                return ""
            if time.monotonic() - started > 300:
                process.kill()
                process.wait()
                target.unlink(missing_ok=True)
                raise TimeoutError(f"Media operation timed out for {source.name}.")
            time.sleep(.1)
        error_text = process.stderr.read()[-500:] if process.stderr else ""
        if process.returncode:
            target.unlink(missing_ok=True)
            raise RuntimeError(error_text or "FFmpeg operation failed.")
    finally:
        if process.stderr:
            process.stderr.close()
    return str(target)


def image_tool(path: str, action: str, *, width: int = 0,
               height: int = 0, quality: int = 82) -> str:
    """Run basic non-destructive image edits with a unique sibling output."""
    source = Path(path).expanduser().resolve(strict=True)
    if source.suffix.lower() not in IMAGE_EXTENSIONS:
        raise ValueError("This image tool supports PNG, JPG, WebP, and BMP files.")
    if importlib.util.find_spec("PIL") is None:
        raise RuntimeError("Image editing is unavailable because Pillow is missing.")
    from PIL import Image
    with Image.open(source) as image:
        if action == "rotate":
            result = image.rotate(-90, expand=True)
            ext = source.suffix.lstrip(".").lower()
        elif action == "resize":
            if not 1 <= width <= 12000:
                raise ValueError("Width must be between 1 and 12,000 pixels.")
            height = max(1, round(image.height * width / image.width))
            result = image.resize((width, height), Image.Resampling.LANCZOS)
            ext = source.suffix.lstrip(".").lower()
        elif action == "crop":
            if not 1 <= width <= image.width or not 1 <= height <= image.height:
                raise ValueError("Crop dimensions must fit inside the source image.")
            left = (image.width - width) // 2
            top = (image.height - height) // 2
            result = image.crop((left, top, left + width, top + height))
            ext = source.suffix.lstrip(".").lower()
        elif action == "compress":
            ext = "jpg"
            result = image.convert("RGB")
        else:
            raise ValueError("Unknown image operation.")
        if ext not in IMAGE_FORMATS:
            ext = "png"
        destination = unique_output(source, action, ext)
        save_options = {"quality": max(20, min(95, quality)), "optimize": True} \
            if ext in {"jpg", "jpeg", "webp"} else {}
        result.save(destination, format=IMAGE_FORMATS[ext], **save_options)
    return str(destination)
