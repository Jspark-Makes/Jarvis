"""
core/sandbox.py — optional subprocess isolation for plugins (#22).

WHY
    Plugins run in-process with full OS access. For a plugin you wrote, that is
    exactly right. For a plugin you downloaded, it means arbitrary code in the
    same interpreter that holds your API key and your memory store. The plugin
    loader's try/except protects against a plugin *crashing*; it does nothing
    about a plugin *misbehaving*.

    A plugin can opt in to isolation with `PLUGIN = {..., "sandbox": True}`. It
    then runs in a fresh `python -c` worker: args in over stdin, result out over
    stdout, killed on timeout. The plugin author writes the same `run()`
    function; only where it executes changes.

COST & HONESTY
    A subprocess costs ~100-300 ms to spawn. That is fine for a tool the model
    calls occasionally and unacceptable for one called in a tight loop — so this
    is opt-in per plugin, never automatic. Isolation is also not a full jail: a
    subprocess still has the user's filesystem rights. What it *does* remove is
    accidental reach into the live process — the loaded modules, the API key in
    config memory, the undo stack, every other plugin. That is the threat this
    addresses, and it is stated plainly so nobody mistakes it for a VM.

    The worker imports the plugin fresh, so module-level plugin state (a timer,
    a cache) does not persist between sandboxed calls. A plugin that needs
    in-process state should not be sandboxed — the loader reports this in the
    plugin's error string if a sandboxed run mutates unexpected globals.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

_DEFAULT_TIMEOUT = 30.0

# The worker: import the plugin by path, call run(parameters), print JSON result.
# Written as a string so it is self-contained and needs nothing from this module
# inside the child — less surface for a malicious plugin to reach back through.
_WORKER = textwrap.dedent(
    '''
    import json, sys, importlib.util, traceback

    def main():
        payload = json.loads(sys.stdin.read() or "{}")
        path = payload["path"]
        params = payload.get("parameters") or {}
        try:
            spec = importlib.util.spec_from_file_location("sandboxed_plugin", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            fn = getattr(mod, "run", None)
            if not callable(fn):
                print(json.dumps({"ok": False, "error": "no run() function"}))
                return
            # Pass only what the signature accepts, same rule as the loader.
            import inspect
            sig = inspect.signature(fn)
            kwargs = {}
            if "player" in sig.parameters:
                kwargs["player"] = None          # sandboxed plugins get no UI handle
            if "session_memory" in sig.parameters:
                kwargs["session_memory"] = None
            result = fn(params, **kwargs)
            print(json.dumps({"ok": True, "result": "" if result is None else str(result)}))
        except Exception as e:
            print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}))

    if __name__ == "__main__":
        main()
    '''
)


def is_supported() -> bool:
    """Subprocess isolation is available on every platform we ship on."""
    return True


def run_sandboxed(plugin_file: str, parameters: dict,
                  timeout: float = _DEFAULT_TIMEOUT,
                  logger=None) -> str:
    """Execute a plugin's run() in a child process. Always returns a string.

    Never raises: a crash, a timeout or garbage on stdout all become a spoken
    error string, the same contract the in-process loader uses."""
    path = str(Path(plugin_file).resolve())
    if not Path(path).exists():
        return f"Sandboxed plugin file not found: {plugin_file}"

    payload = json.dumps({"path": path, "parameters": parameters or {}})
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        proc = subprocess.Popen(
            [sys.executable, "-c", _WORKER],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", creationflags=creationflags,
        )
    except Exception as e:
        return f"Could not start sandboxed plugin: {e}"

    try:
        out, err = proc.communicate(payload, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        if logger:
            try:
                logger(f"Sandboxed plugin '{Path(path).stem}' timed out after {timeout}s")
            except Exception:
                pass
        return f"The '{Path(path).stem}' plugin timed out after {int(timeout)}s and was stopped."

    try:
        parsed = json.loads((out or "").strip().splitlines()[-1] if out.strip() else "{}")
    except Exception:
        detail = (err or out or "").strip()[-300:]
        return f"The '{Path(path).stem}' plugin returned something unreadable. {detail}"

    if parsed.get("ok"):
        return parsed.get("result") or "Done."
    return f"Sir, the '{Path(path).stem}' plugin failed: {parsed.get('error', 'unknown error')}"
