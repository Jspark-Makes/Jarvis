"""
unit_convert — converts between units of the same dimension.

Pure Python, no network, no API. Only dimensions where the maths is exact and
uncontroversial are supported (length, mass, temperature, speed, data, time,
area, volume). Unsupported pairs return a clear refusal rather than a guess —
the assistant must not invent a conversion factor.
"""
from __future__ import annotations

# Base-unit factors (to metre, kilogram, second, bit, etc.)
_FACTORS: dict[str, float] = {
    # length → metre
    "mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0,
    "in": 0.0254, "inch": 0.0254, "ft": 0.3048, "foot": 0.3048,
    "yd": 0.9144, "mi": 1609.344, "mile": 1609.344, "nmi": 1852.0,
    # mass → kilogram
    "mg": 1e-6, "g": 0.001, "kg": 1.0, "t": 1000.0,
    "oz": 0.028349523125, "lb": 0.45359237, "st": 6.35029318,
    # data → byte
    "b": 1.0, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12,
    "kib": 1024.0, "mib": 1024.0**2, "gib": 1024.0**3, "tib": 1024.0**4,
    # time → second
    "ms": 0.001, "s": 1.0, "sec": 1.0, "min": 60.0, "h": 3600.0,
    "hr": 3600.0, "day": 86400.0, "week": 604800.0,
    # speed → m/s
    "mps": 1.0, "kmh": 1000.0 / 3600.0, "mph": 1609.344 / 3600.0,
    "knot": 1852.0 / 3600.0,
    # area → m²
    "sqm": 1.0, "sqkm": 1e6, "sqft": 0.09290304, "acre": 4046.8564224,
    # volume → litre
    "ml": 0.001, "l": 1.0, "litre": 1.0, "liter": 1.0,
    "gallon": 3.785411784, "cup": 0.2365882365,
}

# Temperature is non-linear — handled separately.
_TEMP = {"c", "celsius", "f", "fahrenheit", "k", "kelvin"}


def _to_celsius(v: float, u: str) -> float:
    return {"c": lambda x: x, "f": lambda x: (x - 32.0) * 5.0 / 9.0,
            "k": lambda x: x - 273.15}[u](v)


def _from_celsius(c: float, u: str) -> float:
    return {"c": lambda x: x, "f": lambda x: x * 9.0 / 5.0 + 32.0,
            "k": lambda x: x + 273.15}[u](c)


def _normalise(u: str) -> str:
    return (u or "").strip().lower().rstrip(".s")   # "kms" → "km", "hrs" → "hr"


def unit_convert(parameters: dict, player=None, **_kw) -> str:
    try:
        value = float(parameters.get("value"))
    except (TypeError, ValueError):
        return "Give me a numeric value to convert."
    src = _normalise(str(parameters.get("from_unit") or parameters.get("from") or ""))
    dst = _normalise(str(parameters.get("to_unit") or parameters.get("to") or ""))
    if not src or not dst:
        return "Give me both a source and a target unit."

    if src in _TEMP and dst in _TEMP:
        out = _from_celsius(_to_celsius(value, src), dst)
        return f"{value:g} {src} = {out:,.4g} {dst}"

    if src in _TEMP or dst in _TEMP:
        return f"Cannot convert between {src} and {dst} — different dimensions."

    if src not in _FACTORS or dst not in _FACTORS:
        return f"I don't know the unit '{src if src not in _FACTORS else dst}'."

    out = value * _FACTORS[src] / _FACTORS[dst]
    return f"{value:g} {src} = {out:,.6g} {dst}"
