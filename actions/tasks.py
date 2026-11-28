# -*- coding: utf-8 -*-
"""
actions/tasks.py — the background task tool surface.

Lets JARVIS run long work in the background while remaining conversational:
the tool returns immediately with a task id, JARVIS keeps talking, and when
the job finishes a notification is queued and a HUD toast is raised.
"""

from __future__ import annotations

import json

from core import tasks


def _push_snapshot(player) -> None:
    if player is None or not hasattr(player, "eval_js"):
        return
    payload = json.dumps(tasks.list_tasks(), ensure_ascii=False)
    player.eval_js(f"window.pySetBackgroundTasks({payload});")


# Jobs the model can launch by name. Each receives a cancel event and returns
# a short result string. Adding a job here makes it available to 'run'.
def _job_disk_scan(cancel_evt, drive: str = "C:\\"):
    from actions.disk_map import scan_drive
    data = scan_drive(drive)
    return f"{data.get('n_files', 0):,} files, {data.get('n_dirs', 0):,} folders, {data.get('size', 0)/(1024**3):.1f} GB"


def _job_net_scan(cancel_evt):
    from core import net_probe
    hosts = net_probe.discover(deep=True)
    unknown = [h for h in hosts if h.trust != "trusted"]
    return (f"{len(hosts)} devices, {len(unknown)} not trusted.")


def _job_weather(cancel_evt, city: str = ""):
    if not city:
        return "no city given"
    from actions.weather_report import _fetch_forecast, _fmt_current
    data, err = _fetch_forecast(city)
    return err if err else _fmt_current(data)


_JOBS = {
    "disk_scan": (_job_disk_scan, "Scan a drive and rebuild the disk index", {"drive"}, 120),
    "net_scan":  (_job_net_scan,  "Scan the local network for devices",       set(),    60),
    "weather":   (_job_weather,   "Fetch a city's weather",                   {"city"}, 60),
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "list").strip().lower()
    name = (parameters.get("job") or "").strip().lower()

    if action in ("list", "status"):
        items = tasks.list_tasks()
        if not items:
            _push_snapshot(player)
            return "No background tasks."
        lines = []
        for t in items[:10]:
            # ASCII markers only: this string can end up on a cp1252 console
            # or in the spoken channel, and glyphs like '▶' die on either.
            flag = {"running": "RUNNING", "queued": "QUEUED",
                    "done": "DONE", "failed": "FAILED"}.get(t["state"], t["state"])
            lines.append(f"{t['name']} [{flag}]"
                         + (f" - est. {tasks.format_duration(t['estimated_seconds'])}"
                            + (f", about {tasks.format_duration(t['remaining_seconds'])} left"
                               if t["state"] in ("queued", "running") else ""))
                         + (f" - {t['result'][:60]}" if t.get("result") else ""))
        _push_snapshot(player)
        return "Background tasks: " + " | ".join(lines)

    if action in ("run", "start", "launch"):
        if name not in _JOBS:
            return ("Unknown job. Available: " + ", ".join(sorted(_JOBS)) + ".")
        fn, label, needs, default_estimate = _JOBS[name]
        args = {}
        if "drive" in needs:
            args["drive"] = (parameters.get("drive") or "C:\\").strip() or "C:\\"
        if "city" in needs:
            args["city"] = (parameters.get("city") or "").strip()
        if "city" in needs and not args["city"]:
            return "Tell me which city to check the weather for."
        try:
            default_minutes = max(1, (default_estimate + 59) // 60)
            estimate = int(parameters.get("estimated_minutes", default_minutes)) * 60
            tid = tasks.run_task(
                label,
                lambda evt: fn(evt, **args),
                summary=parameters.get("summary") or label,
                estimated_seconds=estimate,
            )
        except (TypeError, ValueError) as exc:
            return f"Invalid task estimate: {exc}"
        if not tid:
            return ("I already have the maximum number of tasks running. "
                    "Wait for one to finish, sir.")
        _push_snapshot(player)
        return (
            f"Started '{label}' in the background with an estimated "
            f"{tasks.format_duration(estimate)}. I'll let you know when it finishes."
        )

    if action in ("cancel", "stop"):
        tid = (parameters.get("task_id") or "").strip()
        if not tid:
            items = [t for t in tasks.list_tasks() if t["state"] in ("queued", "running")]
            if len(items) == 1:
                tid = items[0]["id"]
            elif not items:
                return "No tasks running."
            else:
                return ("Several tasks are running. Tell me which: "
                        + ", ".join(f"{t['id']} ({t['name']})" for t in items[:5]) + ".")
        cancelled = tasks.cancel(tid)
        _push_snapshot(player)
        return "Cancelled." if cancelled else "That task is already finished."

    return (
        "I can run a job in the background (disk_scan, net_scan, weather), "
        "list tasks with estimates, or cancel one."
    )


if __name__ == "__main__":
    print(run({"action": "run", "job": "net_scan"}))
    import time
    time.sleep(6)
    print(run({"action": "list"}))
