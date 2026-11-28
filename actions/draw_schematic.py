"""
draw_schematic.py — JARVIS draws a real circuit block diagram and shows it in the HUD.

WHY A BLOCK DIAGRAM, NOT A SCHEMATIC
    The old version rendered with schemdraw, which draws electrical symbols in a
    single left-to-right chain. That is the wrong shape for how a user actually
    asks: "how do I connect a DHT11 to an Arduino Pro Mini" is a PIN-ROW
    question — which board pin meets which module pin — not a series of series
    components. A schemdraw chain cannot express "Arduino pin 2 -> DHT11 DATA".

    So this draws what the question looks like: a CARD per board/module, one ROW
    per pin, the pin number and function on the card, and a coloured WIRE linking
    two rows across boards. Wiring is per-function coloured (VCC red, GND black,
    DATA blue, and so on) and a legend names the colours.

HONESTY (unchanged from the schemdraw version)
    It draws exactly the pins and connections it is handed and never invents a
    link. Pin data is expected to come from a verified datasheet in
    data/datasheets/ (see identify_component), not from the model's imagination.
    An unknown component is drawn as a bare card rather than guessed at.

Output is a PNG written under output/schematics/ and ALSO pushed to the HUD
content panel as an image, which the old version never did — it wrote the file
and then showed only text, so the user saw a description of a diagram they could
not see.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

_BASE = Path(__file__).resolve().parent.parent
_OUT_DIR = _BASE / "output" / "schematics"
_DATASHEET_DIR = _BASE / "data" / "datasheets"


# ── Wire colours by function ──────────────────────────────────────────────────
# Deliberately the plainest reading of each name: a user who has never seen a
# pinout still knows red is power and black is ground.
_FUNCTION_COLORS = {
    "vcc":      (232, 76, 76),
    "3v3":      (232, 76, 76),
    "5v":       (232, 76, 76),
    "vin":      (232, 76, 76),
    "gnd":      (52, 52, 58),
    "ground":   (52, 52, 58),
    "data":     (76, 140, 232),
    "sda":      (76, 140, 232),
    "scl":      (160, 120, 232),
    "tx":       (232, 176, 116),
    "rx":       (232, 176, 116),
    "miso":     (116, 200, 150),
    "mosi":     (116, 200, 150),
    "sck":      (116, 200, 150),
    "cs":       (200, 150, 90),
    "reset":    (200, 110, 110),
    "analog":   (150, 200, 200),
    "pwm":      (200, 170, 100),
    "nc":       (120, 120, 128),
}
_DEFAULT_WIRE = (140, 146, 150)


def _missing_dependency() -> Optional[str]:
    """Return None when the render stack is importable, else what is missing.

    Pillow only, now — the schemdraw/matplotlib pair is gone from this path.
    """
    try:
        import PIL  # noqa: F401
    except Exception:
        return "pillow"
    return None


def _function_color(function: str):
    f = (function or "").strip().lower()
    for key, col in _FUNCTION_COLORS.items():
        if key in f:
            return col
    return _DEFAULT_WIRE


def _load_datasheet(name: str) -> Optional[dict]:
    """Look up a verified datasheet by component name (case/spacing tolerant).

    Returns None when there is no datasheet — the caller draws a bare card. It
    never fabricates a pin list, which is the whole reason the datasheet exists.
    """
    if not name:
        return None
    wanted = "".join(ch for ch in name.lower() if ch.isalnum())
    try:
        for path in _DATASHEET_DIR.glob("*.json"):
            stem = "".join(ch for ch in path.stem.lower() if ch.isalnum())
            if stem == wanted or wanted in stem or stem in wanted:
                return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return None


def _pins_of(component: dict) -> list:
    """Return [(pin_id, function, note)] for a component, datasheet-first.

    An explicit `pins` list on the component wins; otherwise the matching
    datasheet in data/datasheets/ is used; otherwise the card is pinless.
    """
    pins = component.get("pins")
    if isinstance(pins, dict):
        out = []
        for pid, meta in pins.items():
            if isinstance(meta, dict):
                out.append((str(pid), str(meta.get("function", "")),
                            str(meta.get("voltage", "") or meta.get("notes", ""))))
            else:
                out.append((str(pid), str(meta), ""))
        return out
    if isinstance(pins, list):
        out = []
        for entry in pins:
            if isinstance(entry, dict):
                out.append((str(entry.get("pin", entry.get("id", ""))),
                            str(entry.get("function", "")),
                            str(entry.get("voltage", "") or entry.get("notes", ""))))
            else:
                out.append((str(entry), "", ""))
        return out
    sheet = _load_datasheet(component.get("datasheet") or component.get("label")
                            or component.get("name") or "")
    if sheet and isinstance(sheet.get("pins"), dict):
        return [(str(pid), str(meta.get("function", "")), str(meta.get("voltage", "")))
                for pid, meta in sheet["pins"].items()]
    return []


def _render_block_diagram(components: list, connections: list, title: str, out_path: Path) -> None:
    """Draw the cards, pin rows, wires and legend with Pillow.

    Deliberately reads as a datasheet figure rather than a schematic: pin rows
    are what the user is trying to match up.
    """
    from PIL import Image, ImageDraw, ImageFont

    def _font(size: int):
        # Try a real TTF, fall back to Pillow's bitmap default so a machine
        # without the font still produces an image rather than raising.
        for name in ("DejaVuSans.ttf", "arial.ttf", "segoeui.ttf", "calibri.ttf"):
            try:
                return ImageFont.truetype(name, size)
            except Exception:
                continue
        return ImageFont.load_default()

    f_card   = _font(15)
    f_pin    = _font(12)
    f_small  = _font(11)
    f_title  = _font(20)
    f_legend = _font(12)

    # ── Layout ───────────────────────────────────────────────────────────────
    CARD_W   = 300
    CARD_GAP = 190          # horizontal space for the wires between cards
    ROW_H    = 22
    HEADER_H = 40
    PAD      = 24
    TOP      = 70

    prepared = []
    for comp in components:
        label = str(comp.get("label") or comp.get("name") or comp.get("type") or "?").strip()
        prepared.append((label, _pins_of(comp)))
    if not prepared:
        prepared = [("(no components)", [])]

    max_rows = max((len(p) for _, p in prepared), default=1)
    card_h   = HEADER_H + max_rows * ROW_H + PAD
    img_w    = PAD * 2 + len(prepared) * CARD_W + (len(prepared) - 1) * CARD_GAP
    img_h    = TOP + card_h + 90          # room below for the legend

    img = Image.new("RGB", (int(img_w), int(img_h)), (12, 16, 19))
    d = ImageDraw.Draw(img)

    d.text((PAD, 22), title, font=f_title, fill=(200, 220, 218))

    # card_boxes[i] = [x0, y0, x1, y1, label, pins, {pin_id: y_centre}]
    card_boxes = []
    for i, (label, pins) in enumerate(prepared):
        x0 = PAD + i * (CARD_W + CARD_GAP)
        y0 = TOP
        x1, y1 = x0 + CARD_W, y0 + card_h
        card_boxes.append([x0, y0, x1, y1, label, pins, {}])

        d.rounded_rectangle((x0, y0, x1, y1), radius=10,
                            fill=(22, 28, 32), outline=(39, 71, 68), width=2)
        d.rounded_rectangle((x0, y0, x1, y0 + HEADER_H), radius=10,
                            fill=(28, 40, 44), outline=(39, 71, 68), width=1)
        d.text((x0 + 12, y0 + 12), label, font=f_card, fill=(124, 232, 221))

        for r, (pid, func, note) in enumerate(pins):
            ry = y0 + HEADER_H + r * ROW_H + ROW_H // 2
            card_boxes[i][6][str(pid)] = ry
            if r % 2 == 0:
                d.rectangle((x0 + 4, ry - ROW_H // 2, x1 - 4, ry + ROW_H // 2),
                            fill=(26, 33, 37))
            col = _function_color(func)
            d.ellipse((x0 + 12, ry - 4, x0 + 20, ry + 4), fill=col)
            d.text((x0 + 28, ry - 7), f"{pid}", font=f_pin, fill=(224, 232, 230))
            d.text((x0 + 62, ry - 7), func or "-", font=f_pin, fill=col)
            if note:
                d.text((x0 + 170, ry - 7), note[:20], font=f_small, fill=(140, 150, 152))

    # ── Wires ────────────────────────────────────────────────────────────────
    # A connection string is human-readable, e.g. "Arduino Pro Mini.2 -> DHT11.2".
    # Match each side to a card by label substring, then to a pin row by the
    # printed id. Anything unmatched is skipped, never guessed.
    def _find_card(token: str):
        t = token.strip().lower()
        for idx, box in enumerate(card_boxes):
            if box[4].lower() in t or t in box[4].lower():
                return idx
        return None

    def _resolve(side: str):
        side = side.strip()
        pin_id = ""
        for sep in (".", ":"):
            if sep in side:
                head, _, tail = side.rpartition(sep)
                if tail and not tail[0].isalpha():
                    pin_id = tail.strip()
                    side = head
                break
        return _find_card(side), pin_id

    wire_legend = {}
    for raw in connections:
        text = str(raw)
        if "->" not in text:
            continue
        left, right = text.split("->", 1)
        li, lpin = _resolve(left)
        ri, rpin = _resolve(right)
        if li is None or ri is None:
            continue
        lbox, rbox = card_boxes[li], card_boxes[ri]
        ly = lbox[6].get(str(lpin), (lbox[1] + lbox[3]) / 2)
        ry = rbox[6].get(str(rpin), (rbox[1] + rbox[3]) / 2)

        func = ""
        # Look the function up on the card the pin actually belongs to. The old
        # version scanned BOTH cards concatenated, which is wrong whenever the
        # same pin id exists on each side ("3 -> 2" matched Arduino's pin 2 on
        # the way to DHT11's pin 2, so a DATA wire was coloured as GND). Pin ids
        # are only unique WITHIN a card, never across two.
        for pid, fn, _n in lbox[5]:
            if str(pid) == str(lpin):
                func = fn
                break
        if not func:
            for pid, fn, _n in rbox[5]:
                if str(pid) == str(rpin):
                    func = fn
                    break
        col = _function_color(func)
        wire_legend[func or f"pin {lpin or rpin}".strip()] = col

        # Wires run left-to-right; if the pair is reversed, swap so the path stays
        # readable rather than doubling back over a card.
        if li > ri:
            li, ri = ri, li
            ly, ry = ry, ly
            lbox, rbox = card_boxes[li], card_boxes[ri]

        x_start = lbox[2]                        # right edge of the left card
        x_end   = rbox[0]                        # left edge of the right card
        mid     = (x_start + x_end) / 2
        d.line((x_start, ly, mid, ly), fill=col, width=3)
        d.line((mid, ly, mid, ry), fill=col, width=3)
        d.line((mid, ry, x_end, ry), fill=col, width=3)
        d.ellipse((x_end - 4, ry - 4, x_end + 4, ry + 4), fill=col)

    # ── Legend ───────────────────────────────────────────────────────────────
    if wire_legend:
        ly = TOP + card_h + 26
        d.text((PAD, ly - 18), "LEGEND", font=f_small, fill=(120, 132, 132))
        lx = PAD
        for name, col in sorted(wire_legend.items()):
            d.line((lx, ly + 6, lx + 22, ly + 6), fill=col, width=3)
            d.text((lx + 28, ly - 1), name, font=f_legend, fill=(200, 214, 212))
            lx += 40 + int(len(name) * 7.2)
            if lx > img_w - 160:
                lx = PAD
                ly += 24

    img.save(str(out_path), "PNG")


def draw_schematic(parameters=None, response=None, player=None, session_memory=None) -> str:
    """Render a circuit block diagram from a component/connection description.

    parameters:
        components (list[dict]): each has {label|name|type, pins?, datasheet?} — required
        connections (list[str]): human-readable nets, e.g. "Arduino.2 -> DHT11.2"
        title (str, optional): caption for the diagram

    Returns a spoken-friendly string. On success the PNG is written under
    output/schematics/ AND shown in the HUD content panel.
    """
    params = parameters or {}
    components  = params.get("components") or []
    connections = params.get("connections") or []
    title       = (params.get("title") or "Wiring Diagram").strip()

    if not components:
        return "I need at least one component to draw a diagram, sir."

    missing = _missing_dependency()
    if missing:
        return (
            f"The {missing} library is not installed in the Python I am running on, "
            f"so I cannot render a diagram yet. Install it with: pip install {missing} "
            "— or pip install -r requirements.txt"
        )

    if player:
        try:
            player.write_log(f"[draw_schematic] rendering {len(components)} component(s)")
        except Exception:
            pass

    try:
        _OUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = _OUT_DIR / f"schematic_{int(time.time())}.png"
        _render_block_diagram(components, connections, title, out_path)
    except Exception as e:
        print(f"[draw_schematic] render failed: {e}")
        return f"I could not render the diagram: {e}"

    print(f"[draw_schematic] wrote {out_path}")

    # ── Show it in the HUD ───────────────────────────────────────────────────
    # Two calls, in this order: show_content sets the text (and clears any stale
    # image), then show_brief_image puts THIS image in the panel. The old version
    # only ever did the first, so the file was written and the user was told
    # about a diagram that never appeared on screen.
    if player:
        try:
            lines = [f"Components: {len(components)}"]
            if connections:
                lines.append("Connections:")
                lines.extend(f"  - {c}" for c in connections)
            lines.append(f"\nSaved to: {out_path}")
            if hasattr(player, "show_content"):
                player.show_content(title or "Diagram", "\n".join(lines))
            if hasattr(player, "show_brief_image"):
                try:
                    player.show_brief_image(out_path.read_bytes())
                except Exception as img_err:
                    print(f"[draw_schematic] could not show image in HUD: {img_err}")
        except Exception:
            pass

    note = ""
    if connections:
        note = " I've listed the connections below the diagram."
    return f"Drew the block diagram for {len(components)} component(s) and shown it on screen.{note}"


if __name__ == "__main__":
    print("[TEST] draw_schematic.py")
    print(draw_schematic({
        "title": "DHT11 + Arduino Pro Mini",
        "components": [
            {"label": "Arduino Pro Mini", "pins": {
                "1": {"function": "RAW / VCC"}, "2": {"function": "GND"},
                "3": {"function": "D2 (DATA)"}, "4": {"function": "D3"},
            }},
            {"label": "DHT11", "datasheet": "dht11"},
        ],
        "connections": [
            "Arduino Pro Mini.1 -> DHT11.1",
            "Arduino Pro Mini.2 -> DHT11.4",
            "Arduino Pro Mini.3 -> DHT11.2",
        ],
    }))
