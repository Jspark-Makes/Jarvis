"""
JARVIS Plugin — Document & Utility Tools (PDF & QR Codes).
Generates QR codes and creates simple PDF documents.
"""

import os
from pathlib import Path
from datetime import datetime

BASE_DIR = Path(__file__).resolve().parent.parent

PLUGIN = {
    "name": "document_tools",
    "description": (
        "Generates QR code images and creates PDF documents from text. "
        "Use this tool when the user says: 'generate QR code for [url/text]', "
        "'create a QR code', 'make a PDF of [content]', 'save this as PDF'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["generate_qr", "create_pdf"],
                "description": "Action to perform: generate_qr or create_pdf.",
            },
            "data": {
                "type": "STRING",
                "description": "Text, URL, or document content.",
            },
            "filename": {
                "type": "STRING",
                "description": "Desired output filename (without directory).",
            },
        },
        "required": ["action", "data"],
    },
}

def _make_qr(data: str, filename: str = "") -> str:
    try:
        import qrcode
    except ImportError:
        return "The 'qrcode' library is required. Install with: pip install qrcode[pil]"

    out_dir = BASE_DIR / "generated_docs"
    out_dir.mkdir(parents=True, exist_ok=True)

    name = filename.strip() or f"qr_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    if not name.endswith(".png"):
        name += ".png"
    out_path = out_dir / name

    qr = qrcode.QRCode(version=1, box_size=10, border=4)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    img.save(str(out_path))

    return f"QR code generated successfully and saved at: {out_path}"

def _make_pdf(content: str, filename: str = "") -> str:
    out_dir = BASE_DIR / "generated_docs"
    out_dir.mkdir(parents=True, exist_ok=True)

    name = filename.strip() or f"document_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    if not name.endswith(".pdf"):
        name += ".pdf"
    out_path = out_dir / name

    try:
        # Check for fpdf or reportlab
        try:
            from fpdf import FPDF
            pdf = FPDF()
            pdf.add_page()
            pdf.set_font("Arial", size=12)
            for line in content.split("\n"):
                pdf.cell(200, 10, txt=line.encode('latin-1', 'replace').decode('latin-1'), ln=1)
            pdf.output(str(out_path))
            return f"PDF created successfully at: {out_path}"
        except ImportError:
            # Simple pure Python text-to-PostScript/PDF or txt fallback
            txt_path = out_path.with_suffix(".txt")
            txt_path.write_text(content, encoding="utf-8")
            return f"Saved document text at {txt_path} (install fpdf for direct PDF export: pip install fpdf2)."
    except Exception as e:
        return f"Failed to generate document: {e}"

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "generate_qr").lower().strip()
    data = (parameters.get("data") or "").strip()
    filename = (parameters.get("filename") or "").strip()

    if not data:
        return "Sir, please provide the text or URL for the operation."

    if action == "generate_qr":
        res = _make_qr(data, filename)
    elif action == "create_pdf":
        res = _make_pdf(data, filename)
    else:
        res = f"Unknown action: '{action}'."

    if player:
        try: player.write_log(f"DOC: {res}")
        except Exception: pass
    return res
