"""Wire every jarvis_core capability into one ToolRegistry.

ONE PLACE, BY DESIGN
    A tool that exists but is not registered is invisible to the brain, the
    agents, the automation engine and the UI. Keeping the wiring in a single
    file means "what JARVIS can do" has exactly one definition, and a test can
    assert every declared tool is reachable.

WHAT IS NOT HERE
    Vision (needs the screen panel), automation (needs a plan), diagnostics
    (plan-based) and agent orchestration are registered by their own modules —
    they are flows, not single-call tools. Their entry points appear here as
    thin tools so the UI can list them.
"""

from __future__ import annotations

import json
import os
import platform
import time
from typing import Any

from jarvis_core.core.registry import ToolRegistry
from jarvis_core.memory.store import MemoryStore
from jarvis_core.safety import levels_table
from jarvis_core.tools import cleanup, disk, duplicates, health, processes, security
from jarvis_core.tools import startup as startup_tools
from jarvis_core.tools import sysinfo


def _availability(module: str) -> Any:
    def check() -> tuple[bool, str]:
        try:
            __import__(module)
            return True, ""
        except Exception as exc:
            return False, f"needs the '{module}' package ({exc})"
    return check


def build(registry: ToolRegistry | None = None, store: MemoryStore | None = None
          ) -> ToolRegistry:
    registry = registry or ToolRegistry()
    store = store or MemoryStore()

    # ── system information (Level 1) ──────────────────────────────────────
    @registry.tool(name="system_info", action="system_info", category="system",
                   description="Operating system, CPU, memory, GPU and drive summary.",
                   params={"section": "all|cpu|memory|gpu|os|uptime"})
    def _system_info(args: dict[str, Any]) -> str:
        section = str(args.get("section") or "all").lower()
        if section == "cpu":
            return _fmt({"cpu": sysinfo.cpu_info()})
        if section == "memory":
            return _fmt({"memory": sysinfo.memory_info()})
        if section == "gpu":
            gpus = sysinfo.gpu_info()
            return ("No GPU reported by Windows." if not gpus else
                    "; ".join(f"{g['name']} ({sysinfo.human_bytes(g['vram_bytes']) if g['vram_bytes'] else 'VRAM unknown'})"
                              for g in gpus))
        if section == "os":
            return _fmt({"os": sysinfo.os_info()})
        return _fmt({"os": sysinfo.os_info(), "cpu": sysinfo.cpu_info(),
                     "memory": sysinfo.memory_info(), "gpus": sysinfo.gpu_info(),
                     "uptime": sysinfo.human_duration(sysinfo.uptime_seconds())})

    @registry.tool(name="system_status", action="system_status", category="system",
                   description="One-line live status: CPU, RAM, uptime, disks, battery.",
                   params={})
    def _status(_args: dict[str, Any]) -> str:
        return health.status_text()

    @registry.tool(name="offline_time", action="system_info", category="system",
                   description="Current local time and date. Works offline.", params={})
    def _time(_args: dict[str, Any]) -> str:
        return time.strftime("%A %d %B %Y, %H:%M:%S")

    @registry.tool(name="offline_date", action="system_info", category="system",
                   description="Today's date. Works offline.", params={})
    def _date(_args: dict[str, Any]) -> str:
        return time.strftime("%A %d %B %Y")

    @registry.tool(name="performance_sample", action="performance_sample",
                   category="performance", agent="pc",
                   description="Live CPU, memory, GPU, temperature and busiest processes.",
                   params={"section": "memory|cpu|all"})
    def _performance(args: dict[str, Any]) -> str:
        sample = health.performance(sample_io=True)
        if args.get("section") == "memory":
            mem = sample.get("memory") or {}
            return (f"RAM {mem.get('used_gb')}/{mem.get('total_gb')} GB "
                    f"({mem.get('percent')}%), available {mem.get('available_gb')} GB.")
        return health.performance_text(sample)

    @registry.tool(name="process_list", action="process_list", category="performance",
                   agent="pc", description="Running processes by CPU or memory.",
                   params={"sort": "cpu|memory", "limit": "int"})
    def _processes(args: dict[str, Any]) -> str:
        rows = processes.list_processes(int(args.get("limit") or 10),
                                        str(args.get("sort") or "memory"))
        if not rows["ok"]:
            raise RuntimeError(rows["error"])
        lines = [f"{p['name']} (pid {p['pid']}) {p['cpu_percent']}% CPU, "
                 f"{sysinfo.human_bytes(p['mem_bytes'])} RAM"
                 for p in rows["processes"][:10]]
        return "\n".join(lines)

    # ── PC health (Level 1) ───────────────────────────────────────────────
    @registry.tool(name="pc_health_report", action="pc_health_report",
                   category="health", agent="pc", availability=_availability("psutil"),
                   description="Full health report: OS, hardware, drives, battery, warnings.",
                   params={"section": "battery|all"})
    def _pc_health(args: dict[str, Any]) -> str:
        if args.get("section") == "battery":
            bat = sysinfo.battery()
            if not bat:
                return "This machine reports no battery."
            return (f"Battery {bat['percent']}%, "
                    f"{'charging/on AC' if bat['plugged'] else 'on battery'}"
                    + (f", health {bat['health_percent']}%" if bat.get("health_percent")
                       else ", health not reported"))
        return health.health_text(health.health_report())

    @registry.tool(name="network_check", action="system_info", category="health",
                   description="Check network interfaces and whether the internet is reachable.",
                   params={})
    def _network(_args: dict[str, Any]) -> str:
        import socket
        import urllib.request
        up = []
        try:
            import psutil
            for name, stats in psutil.net_if_stats().items():
                if stats.isup:
                    up.append(name)
        except Exception:
            pass
        reachable = False
        try:
            urllib.request.urlopen("https://www.google.com/generate_204", timeout=4)
            reachable = True
        except Exception:
            try:
                socket.create_connection(("1.1.1.1", 53), timeout=3).close()
                reachable = True
            except Exception:
                reachable = False
        return (f"Interfaces up: {', '.join(up) or 'none detected'}. "
                f"Internet {'reachable' if reachable else 'NOT reachable'}.")

    # ── disk (Level 1) ────────────────────────────────────────────────────
    @registry.tool(name="disk_scan", action="disk_scan", category="disk",
                   agent="pc", description="Total size and largest files under a folder.",
                   params={"path": "folder", "min_size_mb": "number"})
    def _disk_scan(args: dict[str, Any]) -> str:
        root = str(args.get("path") or os.path.expanduser("~"))
        result = disk.scan(root)
        return disk.summary_text(result)

    @registry.tool(name="disk_largest", action="disk_largest", category="disk",
                   agent="pc", description="The biggest files and folders in a location.",
                   params={"path": "folder or drive", "drive": "C:\\"})
    def _disk_largest(args: dict[str, Any]) -> str:
        root = str(args.get("path") or args.get("drive") or "C:\\")
        folders = disk.folder_sizes(root)
        if not folders:
            return f"Could not read {root}."
        lines = [f"{f['name']}: {f['size_human']}" for f in folders[:8]
                 if f.get("bytes")]
        result = disk.scan(root, max_files=50_000)
        big = [f"{os.path.basename(f['path'])} — {sysinfo.human_bytes(f['size'])}"
               for f in result.largest[:5]]
        return (f"Largest folders in {root}:\n" + "\n".join(lines)
                + ("\nLargest files:\n" + "\n".join(big) if big else "")
                + f"\n({sysinfo.human_bytes(result.total_bytes)} in {result.files:,} files)")

    @registry.tool(name="duplicate_scan", action="duplicate_scan", category="disk",
                   agent="pc", description="Find identical files by content hash. Never deletes.",
                   params={"path": "folder", "min_size_mb": "number"})
    def _duplicates(args: dict[str, Any]) -> str:
        root = str(args.get("path") or os.path.expanduser("~"))
        min_bytes = int(float(args.get("min_size_mb") or 1) * 1024 * 1024)
        result = duplicates.find_duplicates(root, min_size=max(min_bytes, 1))
        return duplicates.summary_text(result)

    @registry.tool(name="cleanup_preview", action="cleanup_preview", category="cleanup",
                   agent="pc", description="Measure reclaimable temporary files. Deletes nothing.",
                   params={"targets": "list of keys"})
    def _cleanup_preview(args: dict[str, Any]) -> str:
        keys = args.get("targets")
        return cleanup.summary_text(cleanup.preview(keys if isinstance(keys, list) else None))

    # ── startup (L1) / toggle (L2, via service) ───────────────────────────
    @registry.tool(name="startup_list", action="startup_list", category="startup",
                   agent="pc", description="Applications that start with Windows.",
                   params={})
    def _startup(_args: dict[str, Any]) -> str:
        return startup_tools.summary_text(startup_tools.list_startup())

    # ── security (Level 1) ────────────────────────────────────────────────
    @registry.tool(name="security_status", action="security_status", category="security",
                   agent="pc", description="Defender, firewall and security recommendations.",
                   params={})
    def _security(_args: dict[str, Any]) -> str:
        return security.summary_text(security.status())

    # ── memory (Level 1 reads) ────────────────────────────────────────────
    @registry.tool(name="memory_search", action="memory_search", category="memory",
                   description="Recall what JARVIS knows about the user or past work.",
                   params={"query": "text"})
    def _memory_search(args: dict[str, Any]) -> str:
        rows = store.search_facts(str(args.get("query") or ""), limit=20)
        if not rows:
            rows = store.search_conversations(str(args.get("query") or ""), limit=8)
            if not rows:
                return "Nothing stored matches that."
            return "\n".join(f"[{time.strftime('%d %b', time.localtime(r['ts']))}] "
                             f"{r['role']}: {r['content'][:160]}" for r in rows)
        return "\n".join(f"{r['category']}/{r['key']}: {r['value']}" for r in rows)

    @registry.tool(name="activity_history", action="memory_search", category="memory",
                   description="Recent JARVIS actions and events.",
                   params={"limit": "int"})
    def _activity(args: dict[str, Any]) -> str:
        rows = store.activity(limit=int(args.get("limit") or 12))
        if not rows:
            return "No activity recorded yet."
        return "\n".join(f"{time.strftime('%H:%M', time.localtime(r['ts']))} "
                         f"[{r['kind']}] {r['text']}" for r in rows)

    # ── models (Level 1) ──────────────────────────────────────────────────
    @registry.tool(name="model_health", action="model_health", category="models",
                   description="Which AI providers are configured and reachable.",
                   params={"refresh": "bool"})
    def _model_health(args: dict[str, Any]) -> str:
        from intelligence.config import load_settings
        settings = load_settings()
        lines = []
        for provider in settings.ordered():
            state = provider.health(refresh=bool(args.get("refresh")))
            if not provider.configured:
                lines.append(f"{provider.label}: not configured")
            elif state.ok:
                models = ", ".join(provider.candidate_models()[:2]) or "no model chosen"
                lines.append(f"{provider.label}: reachable ({models})")
            else:
                lines.append(f"{provider.label}: unreachable ({state.detail})")
            store.set_provider("chat", provider.id,
                               (provider.candidate_models() or ("",))[0])
        return "\n".join(lines)

    @registry.tool(name="help", action="system_info", category="system",
                   description="List what JARVIS can do without the internet.", params={})
    def _help(_args: dict[str, Any]) -> str:
        from jarvis_core.core.intents import catalogue
        lines = ["I keep working offline for these:"]
        for item in catalogue():
            lines.append(f"- {item['example'].replace('_', ' ')} ({item['tool']})")
        lines.append("Anything else goes to your configured AI models.")
        return "\n".join(lines)

    @registry.tool(name="action_levels", action="system_info", category="security",
                   description="The safety level of every declared action.", params={})
    def _levels(_args: dict[str, Any]) -> str:
        return json.dumps(levels_table(), indent=1)

    return registry


def _fmt(payload: dict[str, Any]) -> str:
    """Compact one-line rendering of an info dict."""
    bits: list[str] = []
    for key, value in payload.items():
        if isinstance(value, dict):
            inner = ", ".join(f"{k}={v}" for k, v in value.items() if v not in (None, "", {}))
            bits.append(f"{key}: {inner}")
        elif isinstance(value, list):
            bits.append(f"{key}: {'; '.join(str(v) for v in value[:4]) or 'none'}")
        else:
            bits.append(f"{key}: {value}")
    return " | ".join(bits)
