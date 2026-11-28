"""Offline-first intent recognition.

WHY RULES, NOT A MODEL
    Offline operation is a requirement, not a nicety, and the most common
    commands ("how much RAM", "clean temp files", "what's eating my CPU") are
    about thirty families. A classifier call to decide whether to call a tool
    doubles latency, costs money, and fails exactly when the network is down —
    when local tools matter most. Rules here run in microseconds.

WHAT THIS IS NOT
    It is not an NLU parser. It maps a phrase to ONE tool plus a few extracted
    slots (a drive letter, a folder, a program). When nothing matches it returns
    None and the caller asks a model. False negatives are cheap; false positives
    are not, so patterns are anchored on tool-specific vocabulary.

LANGUAGE
    English and Turkish verbs are included because this machine's owner uses
    both; anything else falls through to the model, which handles every
    language. Nothing here is locale-dependent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Pattern


@dataclass(frozen=True)
class Intent:
    name: str                                  # human label / agent hint
    tool: str                                  # registered tool to run
    args: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.9
    offline: bool = True                       # tool needs no network

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "tool": self.tool, "args": dict(self.args),
                "confidence": self.confidence, "offline": self.offline}


@dataclass(frozen=True)
class _Rule:
    pattern: Pattern[str]
    name: str
    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    group_names: tuple[str, ...] = ()
    confidence: float = 0.85


def _r(patterns: Iterable[str], name: str, tool: str, *,
       args: Optional[dict[str, Any]] = None,
       group_names: tuple[str, ...] = (), confidence: float = 0.85) -> _Rule:
    return _Rule(re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE),
                 name, tool, dict(args or {}), group_names, confidence)


# Order matters: the first matching rule wins, so the more specific rule comes
# first ("delete" before "disk", "startup" before "start").
RULES: tuple[_Rule, ...] = (
    # — screen assistant ————————————————————————————————————————————————
    _r([r"\b(screen ?shot|capture (the )?screen|what('| i)s on my screen|"
        r"look at (my|the) screen|ekranı(mı)? (gör|oku|al))"],
       "screen_look", "screen_capture", confidence=0.95),

    # — security —————————————————————————————————————————————————————
    _r([r"\b(defender|antivirus|firewall|security (status|centre|center|check)|"
        r"güvenlik (durumu|merkezi))\b"],
       "security_status", "security_status", confidence=0.9),

    # — PC health / info —————————————————————————————————————————————
    _r([r"\b(pc health|health report|health check|system health|"
        r"bilgisayar sağlığı|donanım (bilgisi|raporu)|hardware (info|report)|"
        r"windows version|which windows|sistem bilgisi|system info)\b"],
       "pc_health", "pc_health_report", confidence=0.9),
    _r([r"\b(uptime|how long (has|have) (this|the) (pc|computer|machine)|"
        r"ne zamandır açık)\b"],
       "uptime", "system_info", args={"section": "uptime"}, confidence=0.9),
    _r([r"\b(battery|on (battery|ac)|şarj|pil durumu)\b"],
       "battery", "pc_health_report", args={"section": "battery"}, confidence=0.85),
    _r([r"\b(gpu|graphics card|ekran kartı|video card)\b"],
       "gpu", "system_info", args={"section": "gpu"}, confidence=0.9),
    _r([r"\b(cpu|processor|işlemci)\b.*\b(info|model|spec|which|what|hız|modeli)|"
        r"\b(what|which) (cpu|processor)\b|\bişlemci(m|nin)? (modeli|bilgisi)"],
       "cpu_info", "system_info", args={"section": "cpu"}, confidence=0.85),

    # — performance ——————————————————————————————————————————————————
    _r([r"\b(what('| i)s|which|hangi).{0,25}\b(eating|using|hogging)\b.{0,20}"
        r"\b(cpu|ram|memory|cpu'yu|belleği)|"
        r"\btop processes\b|\brunning processes\b|\bprocess list\b|\bproses"],
       "processes", "process_list", confidence=0.9),
    _r([r"\b(how much (ram|memory)|ram usage|memory usage|"
        r"bellek kullanımı|ram kullanımı)\b"],
       "ram", "performance_sample", args={"section": "memory"}, confidence=0.9),
    _r([r"\b(cpu (usage|load|temperature|temp)|performance|"
        r"işlemci kullanımı|performans)\b"],
       "performance", "performance_sample", confidence=0.85),

    # — startup ———————————————————————————————————————————————————————
    _r([r"\b(startup (apps|applications|programs|items)|start ?up manager|"
        r"what (starts|runs) (at|on) (boot|startup)|başlangıç (uygulama|program))"],
       "startup_list", "startup_list", confidence=0.95),
    _r([r"\b(disable|enable|turn off|turn on|kapat|aç)\b.{0,30}"
        r"\b(startup|başlangıç)\b"],
       "startup_toggle", "startup_toggle", confidence=0.9),

    # — cleanup ———————————————————————————————————————————————————————
    _r([r"\b(clean ?up|free (up )?space|clean temp|delete temp|remove junk|"
        r"temizle|yer aç|çöp)\b"],
       "cleanup", "cleanup_preview", confidence=0.9),

    # — disk ——————————————————————————————————————————————————————————
    _r([r"\b(duplicate|aynı) (files?|dosya)|find duplicates?|dedupe"],
       "duplicates", "duplicate_scan", confidence=0.92),
    _r([r"\b(largest|biggest|en büyük) (files?|dosya)|"
        r"what('| i)s taking (up )?(space|disk)|disk (space|usage|full)|"
        r"disk (analiz|dolu)|storage usage"],
       "disk_usage", "disk_largest", confidence=0.9),

    # — diagnostics / repair ——————————————————————————————————————————
    _r([r"\b(diagnos|troubleshoot|why (is|does) (my|the) (pc|app|game|pc)|"
        r"fix (my|the) (pc|error|crash|problem)|repair|hata (analiz|düzelt)|"
        r"bozuk|çöküyor|crash(es|ing)?)\b"],
       "diagnose", "diagnostics_scan", confidence=0.85),

    # — models ————————————————————————————————————————————————————————
    _r([r"\b(which (models?|providers?)|model (status|health|manager)|"
        r"llm (status|health)|provider status|hangi model|model durumu)\b"],
       "model_health", "model_health", confidence=0.92),
    _r([r"\b(switch|use|change)\b.{0,30}\b(local|offline|ollama|lm studio|cloud)\b|"
        r"\bgo offline\b"],
       "privacy_switch", "model_switch", confidence=0.8),

    # — memory ————————————————————————————————————————————————————————
    _r([r"\b(remember (that )?|hatırla|note that |unutmaman gereken )"],
       "remember", "memory_remember", confidence=0.8),
    _r([r"\b(what do you (know|remember)|hatırlıyor musun|recall )"],
       "recall", "memory_search", confidence=0.8),

    # — agents ————————————————————————————————————————————————————————
    _r([r"\b(agent|agents|ajanlar?)\b.*\b(status|list|durum)|"
        r"\bwhat are the agents\b"],
       "agent_status", "agent_status", confidence=0.88),

    # — activity ——————————————————————————————————————————————————————
    _r([r"\b(what (have|did) you (done|do)|activity (history|log)|son aktivite|"
        r"recent (actions|activity)|audit log)\b"],
       "activity", "activity_history", confidence=0.9),

    # — offline command handling ——————————————————————————————————————
    _r([r"^\s*(help|what can you do|yetenekler)\s*\??$|"
        r"\b(com ?mands?|komutlar)\b.{0,20}\b(list|show|neler)\b"],
       "help", "help", confidence=0.95),
    _r([r"\b(time|saat kaç|what('| i)s the time|current time)\b"],
       "time", "offline_time", confidence=0.9),
    _r([r"\b(date|what('| i)s the date|bugün|today'?s date)\b"],
       "date", "offline_date", confidence=0.9),
    _r([r"^(system status|status report|durum raporu)\s*\??$|"
        r"^(status|durum)\s*\??$"],
       "status", "system_status", confidence=0.95),
    _r([r"\b(network check|internet (down|working|status)|internet var mı|"
        r"ping (google|8\.8\.8\.8)|connection (check|test))\b"],
       "network", "network_check", confidence=0.88),
)

# Slots extracted after a rule matches.
_DRIVE = re.compile(r"\b([A-Za-z]):(?:\\|/|$|\s)", re.UNICODE)
_FOLDER = re.compile(r"(?:in|inside|under|folder|directory|içinde|klasörü)\s+[\"']?([A-Za-z0-9 _\\/:.\-~]{3,120})",
                     re.IGNORECASE)
_SIZE = re.compile(r"\b(?:larger than|bigger than|over|üzeri)\s+(\d+(?:\.\d+)?)\s*(kb|mb|gb)", re.I)
_APP = re.compile(r"\b(?:open|launch|start|aç|başlat)\s+([A-Za-z0-9 ._\-]{2,40})", re.IGNORECASE)


def _slots(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if m := _DRIVE.search(text):
        out["drive"] = f"{m.group(1).upper()}:\\"
    if m := _FOLDER.search(text):
        candidate = m.group(1).strip().strip("\"'").rstrip(".")
        if candidate and ".." not in candidate:
            out["path"] = candidate
    if m := _SIZE.search(text):
        unit = {"kb": 1 / 1024, "mb": 1, "gb": 1024}[m.group(2).lower()]
        out["min_size_mb"] = float(m.group(1)) * unit
    return out


def detect(text: str) -> Optional[Intent]:
    """Map one utterance to an Intent, or None when nothing matches confidently."""
    phrase = (text or "").strip()
    if not phrase:
        return None
    for rule in RULES:
        m = rule.pattern.search(phrase)
        if not m:
            continue
        args = dict(rule.args)
        for index, name in enumerate(rule.group_names, start=1):
            value = m.group(index)
            if value:
                args[name] = value
        if rule.tool in ("disk_largest", "duplicate_scan", "cleanup_preview",
                         "disk_scan", "startup_list", "screen_capture",
                         "pc_health_report", "system_info", "performance_sample"):
            for key, value in _slots(phrase).items():
                args.setdefault(key, value)
        if rule.tool == "startup_toggle":
            on = bool(re.search(r"\b(enable|turn on|aç)\b", phrase, re.IGNORECASE))
            args["enabled"] = on
        return Intent(rule.name, rule.tool, args, rule.confidence)
    return None


def catalogue() -> list[dict[str, Any]]:
    """Every tool reachable without a model — the offline capability list."""
    seen: dict[str, str] = {}
    for rule in RULES:
        seen.setdefault(rule.tool, rule.name)
    return [{"tool": tool, "example": name} for tool, name in sorted(seen.items())]
