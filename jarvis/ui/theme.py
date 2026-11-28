"""
jarvis/ui/theme.py — the accent colour model shared by the HUD and the island.

WHY THIS IS A MODULE
    The HUD already had a colour picker. It set ONE CSS variable (`--cyan`) and
    left the rest of the palette alone, so choosing gold produced cyan borders
    with a gold glow — a half-retheme that looked broken. And the choice was
    never saved: `ui_color` was listed as a profile field but nothing read it
    back, so every launch returned to the factory colour.

    This module owns the arithmetic: one accent colour in, the full set of
    derived tokens out (glow, dim, a readable foreground, a panel tint), and the
    same numbers are used by the page's CSS variables and by the native Qt
    island, so they cannot drift apart.

WHAT "CYAN-FIRST" MEANS HERE
    The default is the NEXUS cyan. The HUD's identity colour (amber) is kept as
    a separate "frame" role rather than being replaced: amber marks the
    assistant's own frame and live state, cyan marks data. Recolouring the
    accent changes the data/glow family; it does not make the two roles
    indistinguishable, which is the mistake the old picker made.
"""
from __future__ import annotations

import colorsys
import re
from dataclasses import dataclass

# The factory accent: NEXUS cyan.
DEFAULT_ACCENT = "#26E0D6"

HEX_RE = re.compile(r"^#?(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

# Named presets shown in the HUD's theme menu. Values are the accent; every
# other token is derived, so adding a preset is a one-line change.
PRESETS: dict[str, tuple[str, str]] = {
    "nexus":   ("#26E0D6", "NEXUS Cyan (default)"),
    "gold":    ("#FFB347", "Iron Man Gold"),
    "crimson": ("#FF4A5A", "Crimson Alert"),
    "matrix":  ("#3DFF88", "Matrix Green"),
    "violet":  ("#B08CFF", "Violet Horizon"),
    "ice":     ("#8CD8FF", "Ice Blue"),
}


def is_hex(value: str) -> bool:
    return bool(HEX_RE.match(str(value or "").strip()))


def normalise(value: str, default: str = DEFAULT_ACCENT) -> str:
    """Any accepted spelling -> '#rrggbb'. Invalid input returns the default."""
    text = str(value or "").strip()
    if not is_hex(text):
        return default
    if not text.startswith("#"):
        text = "#" + text
    if len(text) == 4:                     # #abc -> #aabbcc
        text = "#" + "".join(ch * 2 for ch in text[1:])
    return text.lower()


def to_rgb(value: str) -> tuple[int, int, int]:
    text = normalise(value)
    return int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16)


def to_hex(rgb: tuple[float, float, float]) -> str:
    r, g, b = (max(0, min(255, int(round(channel)))) for channel in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def hue_of(value: str) -> float:
    """Hue in degrees 0..360."""
    r, g, b = (channel / 255.0 for channel in to_rgb(value))
    h, _l, _s = colorsys.rgb_to_hls(r, g, b)
    return h * 360.0


def saturation_of(value: str) -> float:
    r, g, b = (channel / 255.0 for channel in to_rgb(value))
    _h, _l, s = colorsys.rgb_to_hls(r, g, b)
    return s


def lightness_of(value: str) -> float:
    r, g, b = (channel / 255.0 for channel in to_rgb(value))
    _h, l, _s = colorsys.rgb_to_hls(r, g, b)
    return l


def from_hsl(hue: float, saturation: float, lightness: float) -> str:
    """HSL -> hex. Hue in degrees; saturation and lightness in 0..1."""
    h = (float(hue) % 360.0) / 360.0
    s = max(0.0, min(1.0, float(saturation)))
    l = max(0.0, min(1.0, float(lightness)))
    r, g, b = colorsys.hls_to_rgb(h, l, s)
    return to_hex((r * 255, g * 255, b * 255))


def shade(value: str, *, lightness_delta: float = 0.0,
          saturation_delta: float = 0.0) -> str:
    """Move a colour along lightness/saturation, keeping its hue."""
    h = hue_of(value)
    s = max(0.0, min(1.0, saturation_of(value) + saturation_delta))
    l = max(0.0, min(1.0, lightness_of(value) + lightness_delta))
    return from_hsl(h, s, l)


def readable_on(value: str) -> str:
    """Return near-black or near-white, whichever contrasts with `value`."""
    r, g, b = to_rgb(value)
    # Relative luminance, sRGB coefficients.
    luminance = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    return "#05070a" if luminance > 0.55 else "#f2f8f8"


@dataclass(frozen=True)
class Palette:
    """Every colour token the HUD and the island need, derived from one accent."""

    accent: str
    glow: str
    dim: str
    faint: str
    ink: str
    panel: str
    rgb: tuple[int, int, int]

    def to_dict(self) -> dict:
        return {
            "accent": self.accent,
            "glow": self.glow,
            "dim": self.dim,
            "faint": self.faint,
            "ink": self.ink,
            "panel": self.panel,
            "rgb": list(self.rgb),
            "hue": round(hue_of(self.accent), 1),
        }

    def css_vars(self) -> dict[str, str]:
        """The CSS custom properties the HUD sets from this palette."""
        r, g, b = self.rgb
        return {
            "--cyan": self.accent,
            "--cyan-glow": self.glow,
            "--cyan-dim": self.dim,
            "--accent-ink": self.ink,
            "--accent-panel": self.panel,
            "--accent-rgb": f"{r}, {g}, {b}",
        }


def palette(accent: str = DEFAULT_ACCENT) -> Palette:
    """Derive the full token set from an accent colour."""
    base = normalise(accent)
    return Palette(
        accent=base,
        glow=shade(base, lightness_delta=0.22, saturation_delta=-0.05),
        dim=shade(base, lightness_delta=-0.24, saturation_delta=-0.15),
        faint=shade(base, lightness_delta=-0.36, saturation_delta=-0.25),
        ink=readable_on(base),
        panel=shade(base, lightness_delta=-0.42, saturation_delta=-0.10),
        rgb=to_rgb(base),
    )


# ── Persistence helpers ─────────────────────────────────────────────────────

def get_saved_accent() -> str:
    """The stored accent, or the default. Never raises."""
    try:
        from memory.config_manager import load_api_keys
        stored = load_api_keys().get("ui_color")
        preset = load_api_keys().get("theme")
        if isinstance(stored, str) and is_hex(stored):
            return normalise(stored)
        if isinstance(preset, str) and preset in PRESETS:
            return PRESETS[preset][0]
    except Exception:
        pass
    return DEFAULT_ACCENT


def save_accent(value: str) -> str:
    """Persist an accent (and the matching preset name, if it is one)."""
    accent = normalise(value)
    try:
        from memory.config_manager import _patch_config
        preset = next((key for key, (colour, _label) in PRESETS.items()
                       if colour.lower() == accent), "")
        _patch_config(ui_color=accent, theme=preset or "custom")
    except Exception:
        pass
    return accent


def presets_payload() -> list[dict]:
    return [
        {"key": key, "label": label, "color": colour,
         "hue": round(hue_of(colour), 1)}
        for key, (colour, label) in PRESETS.items()
    ]
