"""
JARVIS plugin — Expense tracker (receipts → spreadsheet).

Point the webcam at a receipt, or hand it a file, and JARVIS reads it, pulls out
the line items, and appends them to a running spreadsheet — the bridge between the
photo in your hand and a real .xlsx you can open later.

HOW IT READS A RECEIPT
    Uses the existing vision pipeline: the model already in the conversation looks
    at the image and returns structured line items (vendor, date, total, items) as
    an argument. This plugin never runs its own OCR service — it lays out what the
    model extracted, exactly like document_review and quiz do. That keeps it
    offline-friendly and dependency-light.

WHERE THE DATA GOES
    A single running sheet at ~/Desktop/JARVIS_Expenses.xlsx (falls back to home),
    appended to (not overwritten) on each new receipt, using openpyxl if present
    and a CSV fallback if not. "Monthly summary" reads the same file back.

UNDO
    Appending to a sheet registers an undo that removes the rows it just added, so
    a misread receipt is one "undo" away.
"""

from __future__ import annotations

import csv
import time
from datetime import datetime
from pathlib import Path

PLUGIN = {
    "name": "expense_tracker",
    "description": (
        "Logs expenses from receipts (a photo, a file, or the webcam) into a "
        "running spreadsheet, and reports monthly totals by category. Use for: "
        "'log this receipt', 'record this expense', 'scan my receipt', 'how much "
        "did I spend this month', 'show my expense summary'. Also accepts line "
        "items YOU have already read from the image, in `items`."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["log", "summary"],
                "description": "log a new expense, or summarise the month.",
            },
            "items": {
                "type": "STRING",
                "description": (
                    "For log: the line items you extracted from the receipt, as "
                    "lines of 'category|description|amount'. The plugin writes "
                    "these to the sheet. Provide this when you have read a receipt."
                ),
            },
            "vendor": {
                "type": "STRING",
                "description": "Merchant / store name for the whole receipt.",
            },
            "path": {
                "type": "STRING",
                "description": "Optional path to a receipt image or file (for reference).",
            },
            "month": {
                "type": "STRING",
                "description": "For summary: 'YYYY-MM' (default: current month).",
            },
        },
        "required": [],
    },
}


def _output_dir() -> Path:
    desktop = Path.home() / "Desktop"
    return desktop if desktop.is_dir() else Path.home()


def _xlsx_path() -> Path:
    return _output_dir() / "JARVIS_Expenses.xlsx"


def _csv_path() -> Path:
    return _output_dir() / "JARVIS_Expenses.csv"


def _log(player, msg: str) -> None:
    if player:
        try:
            player.write_log(msg)
        except Exception:
            pass


_HEADERS = ["Date", "Vendor", "Category", "Description", "Amount"]


def _append_xlsx(rows: list[list]) -> bool:
    try:
        from openpyxl import Workbook, load_workbook
    except Exception:
        return False
    path = _xlsx_path()
    try:
        if path.exists():
            wb = load_workbook(path)
            ws = wb.active
        else:
            wb = Workbook()
            ws = wb.active
            ws.title = "Expenses"
            ws.append(_HEADERS)
            for c in ws[1]:
                c.font = c.font.copy(bold=True)
        for r in rows:
            ws.append(r)
        wb.save(path)
        return True
    except Exception:
        return False


def _append_csv(rows: list[list]) -> None:
    path = _csv_path()
    new = not path.exists()
    try:
        with path.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(_HEADERS)
            w.writerows(rows)
    except Exception:
        pass


def _parse_items(raw: str) -> list[list]:
    """Parse 'category|description|amount' lines into rows. Tolerant of separators."""
    rows = []
    for line in (raw or "").splitlines():
        line = line.strip().lstrip("-•* ").strip()
        if not line:
            continue
        parts = [p.strip() for p in line.replace(" | ", "|").split("|")]
        cat = parts[0] if parts else "General"
        desc = parts[1] if len(parts) > 1 else ""
        amt = ""
        if len(parts) > 2:
            amt = parts[2]
        else:
            # No pipes: try to pull a trailing number.
            toks = line.split()
            if toks and any(ch.isdigit() for ch in toks[-1]):
                amt = toks[-1]
                desc = " ".join(toks[:-1])
        try:
            amt_val = float("".join(ch for ch in str(amt) if ch.isdigit() or ch in ".-"))
        except ValueError:
            amt_val = 0.0
        rows.append([datetime.now().strftime("%Y-%m-%d"), "", cat or "General",
                     desc or line, amt_val])
    return rows


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "log").strip().lower()

    if action == "summary":
        month = (parameters.get("month") or datetime.now().strftime("%Y-%m")).strip()
        total = 0.0
        by_cat: dict[str, float] = {}
        n = 0
        # Prefer the xlsx if present.
        path = _xlsx_path()
        rows_read = []
        if path.exists():
            try:
                from openpyxl import load_workbook
                wb = load_workbook(path)
                ws = wb.active
                for r in ws.iter_rows(min_row=2, values_only=True):
                    rows_read.append(r)
            except Exception:
                rows_read = []
        if not rows_read:
            cp = _csv_path()
            if cp.exists():
                try:
                    with cp.open(encoding="utf-8") as f:
                        rows_read = [tuple(r) for r in csv.reader(f)][1:]
                except Exception:
                    rows_read = []

        for r in rows_read:
            if not r or len(r) < 5:
                continue
            date = str(r[0] or "")
            if month and not date.startswith(month):
                continue
            try:
                amt = float(r[4] or 0)
            except (TypeError, ValueError):
                continue
            total += amt
            by_cat[r[2] or "General"] = by_cat.get(r[2] or "General", 0.0) + amt
            n += 1

        if n == 0:
            return f"No expenses recorded for {month}."
        lines = [f"• {k}: {v:.2f}" for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1])]
        if player:
            try:
                player.show_content(f"💸 EXPENSES {month}",
                                    f"Total: {total:.2f}  ({n} items)\n\n" + "\n".join(lines))
            except Exception:
                pass
        return (f"For {month}: {n} expenses totalling {total:.2f}.\n"
                + "\n".join(lines))

    # log
    raw_items = parameters.get("items") or ""
    vendor = (parameters.get("vendor") or "").strip()
    if not raw_items.strip():
        return ("I didn't get any line items. Read the receipt and pass the items "
                "as 'category|description|amount' lines, or show me the receipt so "
                "I can read it first.")

    rows = _parse_items(raw_items)
    if vendor:
        for r in rows:
            r[1] = vendor
    if not rows:
        return "I couldn't parse any line items from that."

    started_at = len(rows)   # how many rows we are about to add
    used_xlsx = _append_xlsx(rows)
    if not used_xlsx:
        _append_csv(rows)

    # Undo: remove the rows we just added.
    def _undo():
        try:
            if used_xlsx and _xlsx_path().exists():
                from openpyxl import load_workbook
                wb = load_workbook(_xlsx_path())
                ws = wb.active
                for _ in range(started_at):
                    if ws.max_row > 1:
                        ws.delete_rows(ws.max_row)
                wb.save(_xlsx_path())
                return "Removed the logged rows."
            cp = _csv_path()
            if cp.exists():
                lines = cp.read_text(encoding="utf-8").splitlines()
                keep = lines[:-started_at] if started_at < len(lines) else lines[:1]
                cp.write_text("\n".join(keep) + "\n", encoding="utf-8")
                return "Removed the logged rows."
        except Exception as e:
            return f"Could not undo the log: {e}"
        return "Nothing to undo."

    try:
        from core.undo import push_undo
        push_undo("expense log", _undo)
    except Exception:
        pass

    total = sum(float(r[4] or 0) for r in rows)
    where = _xlsx_path().name if used_xlsx else _csv_path().name
    _log(player, f"JARVIS: Logged {len(rows)} expense(s) → {where}")
    warn = "" if used_xlsx else " (openpyxl not installed, so I saved CSV instead)"
    return (f"Logged {len(rows)} item(s) totalling {total:.2f} to {where}{warn}.")
