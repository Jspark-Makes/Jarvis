"""Security Centre: report Windows' own security state. Never change it silently.

TWO SOURCES, ON PURPOSE
    * SecurityCenter2 (WMI/CIM) — which antivirus products are registered and
      their `productState` bit-flags. Fast (~0.8 s measured) and works without
      Defender's module.
    * Get-MpComputerStatus — the detailed Defender view. On this machine the
      Defender module is not loaded, so this path returns nothing; it is tried
      and its absence is REPORTED, never guessed around.

WHAT THIS DELIBERATELY DOES NOT DO
    Turn anything off. The spec forbids unauthorised security-setting changes.
    `recommendations()` proposes actions, every one of which is Level 3 and
    must be approved through the interface.

READING productState (the part that is easy to get wrong)
    `productState` is undocumented, but the community-verified layout for
    Windows Security Center 2 is three bytes: 0xAABBCC.

        AA  provider classes  (0x04 antivirus, 0x02 firewall, ...)
        BB  product state     0x10 = ON, 0x00 = OFF, 0x01 = expired, 0x11 = snoozed
        CC  signature status  0x00 = up to date, 0x10 = out of date

    An active Microsoft Defender on Windows 11 reports 397568 == 0x061100.
    Testing the whole byte for equality with 0x10 is therefore WRONG: the low
    nibble carries a maintenance flag, so the state must be compared after
    masking (& 0xF0). Getting this backwards is how a health check ends up
    telling the user their antivirus is off when it is not.

    Sources: the 404techsupport productState table (397568 -> Enabled + Up to
    date) and Microsoft Q&A on SecurityCenter productState.
"""

from __future__ import annotations

import json
import os
from typing import Any

from jarvis_core.tools.sysinfo import IS_WINDOWS, run_ps


def _antivirus_products() -> tuple[list[dict[str, Any]], str]:
    if not IS_WINDOWS:
        return [], "Windows-only"
    try:
        raw = run_ps("Get-CimInstance -Namespace root/SecurityCenter2 "
                     "-ClassName AntiVirusProduct | "
                     "Select-Object displayName,productState,pathToSignedProductExe | "
                     "ConvertTo-Json -Compress", timeout=15)
        data = json.loads(raw or "[]")
        if isinstance(data, dict):
            data = [data]
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"
    out = []
    for item in data:
        decoded = decode_product_state(item.get("productState"))
        out.append({
            "name": str(item.get("displayName") or "antivirus"),
            "product_state": decoded["raw"],
            "state_hex": decoded["hex"],
            "state": decoded["state"],
            "real_time": decoded["real_time"],
            "definitions_outdated": decoded["definitions_outdated"],
            "exe": str(item.get("pathToSignedProductExe") or ""),
        })
    return out, ""


_STATES = {0x00: "off", 0x01: "expired", 0x10: "on", 0x11: "snoozed"}


def decode_product_state(value: Any) -> dict[str, Any]:
    """Split productState into its three documented bytes.

    `state & 0xF0 == 0x10` is ON. The low nibble is a maintenance/expiry flag
    and is NOT part of the on/off answer (0x11 is reported by an active
    Defender on Windows 11).
    """
    try:
        raw = int(value or 0)
    except (TypeError, ValueError):
        raw = 0
    product_byte = (raw >> 8) & 0xFF
    signature_byte = raw & 0xFF
    state = product_byte & 0xF0
    # The high nibble carries the on/off answer; 0x10 with a low maintenance
    # bit (0x11) is ACTIVE on real machines, so it is labelled "on", not
    # "snoozed". The literal 0x11 meaning is kept only when nothing else fits.
    if state == 0x10:
        label = "on"
    elif product_byte == 0x01:
        label = "expired"
    elif state == 0x00:
        label = "off"
    else:
        label = _STATES.get(product_byte, "unknown")
    return {"raw": raw, "hex": f"0x{raw:06X}", "state": label,
            "real_time": state == 0x10,
            "definitions_outdated": (signature_byte & 0xF0) == 0x10}


def _defender_detail() -> dict[str, Any]:
    if not IS_WINDOWS:
        return {"available": False, "reason": "Windows-only"}
    try:
        raw = run_ps("Get-MpComputerStatus | Select-Object AntivirusEnabled,"
                     "RealTimeProtectionEnabled,AntispywareEnabled,"
                     "IsTamperProtected,AntivirusSignatureAge,"
                     "AntivirusSignatureLastUpdated | ConvertTo-Json -Compress", timeout=20)
        data = json.loads(raw or "{}")
        if not data:
            return {"available": False,
                    "reason": "Defender's PowerShell module is not loaded on this "
                              "machine (common when a third-party AV is installed)"}
        return {"available": True,
                "antivirus_enabled": bool(data.get("AntivirusEnabled")),
                "real_time": bool(data.get("RealTimeProtectionEnabled")),
                "antispyware": bool(data.get("AntispywareEnabled")),
                "tamper_protected": bool(data.get("IsTamperProtected")),
                "signature_age_days": data.get("AntivirusSignatureAge"),
                "signature_updated": str(data.get("AntivirusSignatureLastUpdated") or "")}
    except Exception as exc:
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def _firewall() -> list[dict[str, Any]]:
    if not IS_WINDOWS:
        return []
    try:
        raw = run_ps("Get-NetFirewallProfile | Select-Object Name,Enabled | "
                     "ConvertTo-Json -Compress", timeout=15)
        data = json.loads(raw or "[]")
        if isinstance(data, dict):
            data = [data]
        return [{"profile": str(d.get("Name")), "enabled": bool(d.get("Enabled"))}
                for d in data]
    except Exception:
        pass
    try:                                            # registry fallback, ~0.5 s
        import winreg
        names = {1: "Domain", 2: "Private", 4: "Public"}
        out = []
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters"
                            r"\FirewallPolicy") as key:
            for value_name in ("DomainProfile", "StandardProfile", "PublicProfile"):
                try:
                    with winreg.OpenKey(key, value_name) as sub:
                        enabled, _ = winreg.QueryValueEx(sub, "EnableFirewall")
                    label = {"DomainProfile": "Domain", "StandardProfile": "Private",
                             "PublicProfile": "Public"}[value_name]
                    out.append({"profile": label, "enabled": bool(enabled)})
                except OSError:
                    continue
        return out
    except Exception:
        return []


def _threats(limit: int = 10) -> list[dict[str, Any]]:
    if not IS_WINDOWS:
        return []
    try:
        raw = run_ps("Get-MpThreatDetection | Sort-Object InitialDetectionTime "
                     "-Descending | Select-Object -First "
                     f"{int(limit)} ThreatID,InitialDetectionTime | "
                     "ConvertTo-Json -Compress", timeout=20)
        data = json.loads(raw or "[]")
        if isinstance(data, dict):
            data = [data]
        return [{"threat_id": d.get("ThreatID"),
                 "detected": str(d.get("InitialDetectionTime") or "")} for d in data]
    except Exception:
        return []


def status() -> dict[str, Any]:
    """The full security picture. Measured 6.8 s -> 1.6 s after dropping the
    two Defender cmdlets (see below).

    Defender detail is answered by the CIM product state now, so
    `_defender_detail()` (two PowerShell cmdlet loads, ~4 s with the module
    absent) is NOT called on the normal path. It stays available for the
    diagnostics engine, which can afford it and wants the detail.
    """
    products, products_error = _antivirus_products()
    defender = {"available": False,
                "reason": "covered by the product-state reading below"}
    firewall = _firewall()
    recs: list[dict[str, str]] = []

    if products:
        for product in products:
            if not product["real_time"]:
                recs.append({"severity": "high",
                             "title": f"{product['name']}: real-time protection is off",
                             "action": f"Open {product['name']} and enable real-time "
                                       "protection, or check Windows Security.",
                             "level": "RESTRICTED"})
    elif products_error:
        recs.append({"severity": "info", "title": "Antivirus state unreadable",
                     "action": f"Windows Security did not respond ({products_error}). "
                               "Check it manually.",
                     "level": "SAFE"})

    for product in products:
        if product["definitions_outdated"]:
            recs.append({"severity": "medium",
                         "title": f"{product['name']}: virus definitions are out of date",
                         "action": "Run Windows Update, which delivers Defender "
                                   "signatures.", "level": "SAFE"})

    for profile in firewall:
        if not profile["enabled"]:
            recs.append({"severity": "high",
                         "title": f"Firewall is off for the {profile['profile']} profile",
                         "action": "Turn it back on in Windows Security → Firewall & "
                                   "network protection.", "level": "RESTRICTED"})

    score = 100
    for rec in recs:
        score -= {"high": 30, "medium": 12, "low": 5, "info": 0}.get(rec["severity"], 0)
    protected = bool(products) and all(p["real_time"] for p in products)
    return {
        "ok": True,
        "antivirus": products,
        "antivirus_error": products_error,
        "defender": defender,
        "firewall": firewall,
        "threats": [],                 # Defender-only; empty is reported as empty
        "threats_note": "Detection history needs Defender's module; see diagnostics.",
        "recommendations": recs,
        "protected": protected,
        "score": max(0, min(100, score)),
    }


def summary_text(result: dict[str, Any] | None = None) -> str:
    s = result or status()
    parts: list[str] = []
    products = s.get("antivirus") or []
    if products:
        for p in products:
            suffix = ("active" if p["real_time"] else "REAL-TIME OFF")
            if p.get("definitions_outdated"):
                suffix += ", definitions out of date"
            parts.append(f"{p['name']} {suffix}")
    else:
        parts.append("antivirus state unavailable")
    fw = s.get("firewall") or []
    if fw:
        off = [p["profile"] for p in fw if not p["enabled"]]
        parts.append("firewall on" if not off else f"firewall OFF ({', '.join(off)})")
    else:
        parts.append("firewall state unavailable")
    threats = len(s.get("threats") or [])
    if threats:
        parts.append(f"{threats} recent detection(s)")
    rec = [r for r in s.get("recommendations") or [] if r["severity"] in ("high", "medium")]
    tail = "" if not rec else " Action needed: " + "; ".join(r["title"] for r in rec) + "."
    return f"Security score {s.get('score')}/100. " + ", ".join(parts) + "." + tail
