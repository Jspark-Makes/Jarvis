"""
Plugin discovery, validation, collision detection, and dispatch.

Discovery runs once (JarvisLive.__init__ calls discover_plugins()); the resulting
PluginRegistry is cached for the process lifetime. Enable/disable state is re-read
from config on every call to get_tool_declarations() / run() / list_for_ui(), so
toggling a plugin does not require restarting the app or re-importing anything.
"""
from __future__ import annotations

import importlib.util
import inspect
import re
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from memory.config_manager import get_plugin_enabled
_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
_DEFAULT_PARAMS = {"type": "OBJECT", "properties": {}}


# Installed distribution names, lower-cased, built once per process.
#
# This used to be rebuilt inside _missing_distributions() on EVERY call, and
# that function runs once per plugin. Measured: 32 plugins took 6667 ms, which
# was the single largest item in startup - the window sat blank for it. The
# scan itself is only ~11 ms, so caching it removes essentially all of that.
_INSTALLED_CACHE: set[str] | None = None


def _installed_distributions() -> set[str]:
    """Case-insensitive set of installed distribution names (cached)."""
    global _INSTALLED_CACHE
    if _INSTALLED_CACHE is not None:
        return _INSTALLED_CACHE
    installed: set[str] = set()
    try:
        from importlib.metadata import distributions
        for dist in distributions():
            try:
                installed.add((dist.metadata["Name"] or "").strip().lower())
            except Exception:
                continue
    except Exception:
        installed = set()
    _INSTALLED_CACHE = installed
    return installed


def _missing_distributions(requires: list) -> list[str]:
    """Check declared pip requirements with importlib.metadata.

    #15 — a plugin that needs GitPython used to fail at import with a bare
    ModuleNotFoundError traceback and no guidance. A plugin can now declare
    PLUGIN = {..., "requires": ["GitPython>=3.1"]} and the loader reports a
    clean, actionable 'install: pip install GitPython' instead. Returns the list
    of requirements that are NOT satisfied (empty == all present).

    Only the distribution NAME is checked, not the version specifier — enough to
    turn a stack trace into an instruction without pretending to be a resolver.
    """
    missing: list[str] = []
    installed = _installed_distributions()

    for spec in requires or []:
        if not isinstance(spec, str) or not spec.strip():
            continue
        name = re.split(r"[<>=!~\[; ]", spec.strip(), 1)[0].strip()
        if not name:
            continue
        low = name.lower()
        # 1) installed distribution name, with -/_ normalisation.
        if (low in installed or low.replace("-", "_") in installed
                or low.replace("_", "-") in installed):
            continue
        # 2) the requirement may actually be the importable module name.
        try:
            if importlib.util.find_spec(name) is not None:
                continue
        except Exception:
            pass
        # 3) last resort: the historical exact lookup (older Python).
        try:
            from importlib.metadata import distribution
            distribution(name)
            continue
        except Exception:
            pass
        missing.append(spec.strip())
    return missing

def _pip_names(requires: list) -> list[str]:
    return [re.split(r"[<>=!~\[; ]", s.strip(), 1)[0].strip()
            for s in (requires or []) if isinstance(s, str) and s.strip()]

@dataclass
class PluginRecord:
    name: str
    version: str = "1.0.0"
    description: str = ""
    parameters: dict = field(default_factory=lambda: dict(_DEFAULT_PARAMS))
    run: Optional[Callable] = None
    file: str = ""
    file_path: str = ""             # absolute path, for sandbox re-import
    valid: bool = False
    error: str = ""
    sandbox: bool = False            #22 — run in a subprocess?
    requires: list = field(default_factory=list)   #15 — pip requirements
    permissions: list[str] = field(default_factory=list)


class PluginRegistry:
    def __init__(self, plugins: dict[str, PluginRecord], logger: Callable[[str], None],
                 core_tool_names: Optional[set[str]] = None):
        self._plugins = plugins          # name -> PluginRecord, VALID entries only
        self._all_records: list[PluginRecord] = []   # valid + invalid, for UI listing
        self._logger = logger
        self._core_tool_names = set(core_tool_names or ())  # FIX: retain collision rules for hot reload.
        import threading
        self._lock = threading.Lock()    #16 — guards hot-reload swaps

    # -- called by main.py at LiveConnectConfig build time --
    def get_tool_declarations(self) -> list[dict]:
        decls = []
        # FIX: iterate over a stable snapshot while the watcher may reload plugins.
        with self._lock:
            records = list(self._plugins.items())
        for name, rec in records:
            if get_plugin_enabled(name):
                decls.append({
                    "name": rec.name,
                    "description": rec.description,
                    "parameters": rec.parameters,
                })
        return decls

    def has(self, name: str) -> bool:
        # FIX: synchronize reads with atomic hot-reload writes.
        with self._lock:
            return name in self._plugins

    # -- called by main.py from _execute_tool's else branch --
    def run(self, name: str, parameters: dict, player=None, session_memory=None) -> str:
        # FIX: take a stable record reference before executing outside the registry lock.
        with self._lock:
            rec = self._plugins.get(name)
        if rec is None or not rec.valid:
            return f"Plugin '{name}' is not available."
        if not get_plugin_enabled(name):
            return f"The '{name}' plugin is currently disabled."
        #22 — opted-in isolation. The plugin's file is re-imported in a child
        # process; args go over stdin, the result comes back over stdout. Same
        # run() signature on the author's side, so this is transparent.
        if getattr(rec, "sandbox", False):
            try:
                from core import sandbox
                return sandbox.run_sandboxed(rec.file_path or rec.file, parameters,
                                              logger=self._logger)
            except Exception as e:
                self._logger(f"Sandbox launch failed for '{name}': {e}")
                return f"Sir, the '{name}' plugin could not be isolated: {e}"
        try:
            return _call_run(rec.run, parameters, player, session_memory) or "Done."
        except Exception as e:
            self._logger(f"Plugin '{name}' crashed during run(): {e}")
            traceback.print_exc()
            return f"Sir, the '{name}' plugin failed: {e}"

    #16 — hot reload: replace exactly one plugin's record atomically.
    def reload_one(self, name: str, record: "PluginRecord") -> str:
        """Swap a single entry in place. The dict is the unit of truth, so this is
        a targeted mutation, not a rebuild. Called by the file watcher."""
        with self._lock:
            # FIX: apply the same core-tool and duplicate-name checks during hot reload.
            if record.valid and record.name in self._core_tool_names:
                record = PluginRecord(
                    name=record.name, file=record.file, file_path=record.file_path,
                    error=f"Name '{record.name}' collides with a core tool — rejected.",
                )
            elif record.valid and record.name in self._plugins and self._plugins[record.name].file != record.file:
                other = self._plugins[record.name].file
                record = PluginRecord(
                    name=record.name, file=record.file, file_path=record.file_path,
                    error=f"Name '{record.name}' already used by plugin '{other}' — rejected.",
                )
            old = self._plugins.get(name)
            if record.valid and old is not None and old.file == record.file and old.name != record.name:
                # FIX: remove the old dictionary key when a hot-reloaded plugin is renamed.
                self._plugins.pop(name, None)
            if record.valid:
                # FIX: index the active registry by the plugin's new declared name.
                self._plugins[record.name] = record
                result = f"Reloaded plugin '{record.name}'."
            else:
                self._plugins.pop(name, None)
                result = f"Plugin '{name}' unloaded: {record.error or 'now invalid'}"
            # FIX: keep the UI record synchronized with the live registry.
            self._all_records = [r for r in self._all_records if r.file != record.file]
            self._all_records.append(record)
            return result

    def remove(self, name: str) -> None:
        with self._lock:
            # FIX: remove both the active entry and its stale UI record.
            old = self._plugins.pop(name, None)
            file_name = old.file if old else f"{name}.py"
            self._all_records = [r for r in self._all_records if r.file != file_name and r.name != name]

    # -- called by ui.py's Plugin Manager overlay --
    def list_for_ui(self) -> list[dict]:
        out = []
        # FIX: snapshot UI records before formatting while hot reload may replace one.
        with self._lock:
            records = list(self._all_records)
        for rec in records:
            out.append({
                "name": rec.name,
                "version": rec.version,
                "description": rec.description,
                "file": rec.file,
                "valid": rec.valid,
                "error": rec.error,
                "enabled": get_plugin_enabled(rec.name) if rec.valid else False,
                "sandbox": bool(getattr(rec, "sandbox", False)),      #22
                "requires": list(getattr(rec, "requires", []) or []), #15
                "permissions": list(getattr(rec, "permissions", []) or []),
            })
        return out
    def reload_from_file(self, path: "Path") -> str:
        """Re-import one plugin file and swap it into the registry (#16).

        Called by the watcher on a file change. Reuses the same validate +
        collision rules as full discovery, so a hot reload can never introduce a
        name that a cold start would have rejected.
        """
        p = Path(path)
        if p.name.startswith("_"):
            return ""
        module_name = f"plugins.{p.stem}"
        # FIX: remember the previous declared name so metadata renames remove the old key.
        with self._lock:
            previous = next((r.name for r in self._all_records if r.file == p.name), p.stem)
        try:
            # Drop the old module so edits are actually seen (import caching).
            sys.modules.pop(module_name, None)
            spec = importlib.util.spec_from_file_location(module_name, p)
            if spec is None or spec.loader is None:
                raise ImportError("could not build import spec")
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)
            rec = _validate(module, p.name, str(p))
        except Exception as e:
            # The edit broke the file: unload it rather than keep serving the old
            # code silently, and say why. A valid plugin name is taken from the
            # filename so the UI can still show which file broke.
            self.remove(p.stem)
            return f"Plugin '{p.stem}' failed to reload: {e}"
        # FIX: reload against the previous key, not only the new metadata name.
        return self.reload_one(previous, rec)


def _call_run(run_fn, parameters, player, session_memory):
    """Invoke run() passing only the kwargs it actually declares (or all of them
    if it has **kwargs), so a minimal `def run(parameters):` plugin still works."""
    sig = inspect.signature(run_fn)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    kwargs = {}
    if has_var_kw or "player" in sig.parameters:
        kwargs["player"] = player
    if has_var_kw or "session_memory" in sig.parameters:
        kwargs["session_memory"] = session_memory
    return run_fn(parameters, **kwargs)


def _validate(module, filename: str, file_path: str = "") -> PluginRecord:
    """Returns a PluginRecord; .valid=False + .error set on any problem. Never raises."""
    plugin_meta = getattr(module, "PLUGIN", None)
    if not isinstance(plugin_meta, dict):
        return PluginRecord(name=Path(filename).stem, file=filename, file_path=file_path,
                             error="Missing PLUGIN dict constant.")

    name = plugin_meta.get("name")
    if not isinstance(name, str) or not _NAME_RE.match(name):
        return PluginRecord(name=str(name or Path(filename).stem), file=filename,
                             error="PLUGIN['name'] missing or not a valid identifier "
                                   "(letters/digits/underscore, must start with letter/underscore).")

    description = plugin_meta.get("description")
    if not isinstance(description, str) or not description.strip():
        return PluginRecord(name=name, file=filename,
                             error="PLUGIN['description'] missing or empty.")

    version = plugin_meta.get("version", "1.0.0")
    if not isinstance(version, str) or not version.strip():
        return PluginRecord(name=name, file=filename,
                             error="PLUGIN['version'] must be a non-empty string.")

    permissions = plugin_meta.get("permissions", [])
    if not isinstance(permissions, list) or not all(
            isinstance(item, str) and item.strip() for item in permissions):
        return PluginRecord(name=name, file=filename,
                             error="PLUGIN['permissions'] must be a list of strings.")

    parameters = plugin_meta.get("parameters", _DEFAULT_PARAMS)
    if not isinstance(parameters, dict) or parameters.get("type") != "OBJECT":
        return PluginRecord(name=name, file=filename,
                             error="PLUGIN['parameters'] must be a dict with \"type\": \"OBJECT\".")

    run_fn = getattr(module, "run", None)
    if not callable(run_fn):
        return PluginRecord(name=name, file=filename, file_path=file_path,
                             error="Missing callable run(parameters, ...) function.")

    #15 — declared pip requirements. A missing dependency is a clean, actionable
    # rejection instead of a ModuleNotFoundError traceback at import time.
    requires = plugin_meta.get("requires") or []
    if requires and not isinstance(requires, list):
        return PluginRecord(name=name, file=filename, file_path=file_path,
                             error="PLUGIN['requires'] must be a list of requirement strings.")
    missing = _missing_distributions(requires)
    if missing:
        pip = " ".join(_pip_names(missing))
        return PluginRecord(name=name, file=filename, file_path=file_path,
                             valid=False, requires=list(requires),
                             error=("Missing dependency — install: pip install " + pip))

    #22 — opt-in subprocess isolation.
    sandboxed = bool(plugin_meta.get("sandbox", False))

    return PluginRecord(name=name, version=version.strip(),
                         description=description.strip(), parameters=parameters,
                         run=run_fn, file=filename, file_path=file_path, valid=True,
                         error="", sandbox=sandboxed, requires=list(requires),
                         permissions=[item.strip() for item in permissions])


def discover_plugins(plugins_dir: Path, core_tool_names: set[str],
                      logger: Callable[[str], None] = print) -> PluginRegistry:
    """
    Scans plugins_dir for *.py files (skips files starting with '_', e.g. __init__.py,
    _template.py, and any shared-helper modules an author prefixes with '_').
    Import errors, validation errors, and name collisions are logged and the offending
    file is skipped — they NEVER raise out of this function and never abort the scan
    of remaining files.
    """
    plugins_dir.mkdir(parents=True, exist_ok=True)
    valid: dict[str, PluginRecord] = {}
    all_records: list[PluginRecord] = []

    files = sorted(plugins_dir.glob("*.py"), key=lambda p: p.name)  # deterministic order
    for path in files:
        if path.name.startswith("_"):
            continue
        try:
            module_name = f"plugins.{path.stem}"
            spec = importlib.util.spec_from_file_location(module_name, path)
            if spec is None or spec.loader is None:
                raise ImportError("could not build import spec")
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            try:
                spec.loader.exec_module(module)
            except Exception:
                sys.modules.pop(module_name, None)
                raise

            rec = _validate(module, path.name, str(path))

            if rec.valid and rec.name in core_tool_names:
                rec = PluginRecord(name=rec.name, file=path.name, file_path=str(path),
                                    error=f"Name '{rec.name}' collides with a core tool — rejected.")
            elif rec.valid and rec.name in valid:
                other = valid[rec.name].file
                rec = PluginRecord(name=rec.name, file=path.name,
                                    error=f"Name '{rec.name}' already used by plugin '{other}' — rejected.")

        except Exception as e:
            rec = PluginRecord(name=path.stem, file=path.name,
                                error=f"Failed to load: {e}")
            traceback.print_exc()

        all_records.append(rec)
        if rec.valid:
            valid[rec.name] = rec
        else:
            # Name the offender and the reason. A bare "1 failed" count left the
            # user with no way to tell WHICH plugin broke or why ("1 plugin
            # failed and I can't see it"). One concise line per failure is
            # worth the noise: it turns a mystery into an actionable message.
            logger(f"Plugin '{rec.file}' failed: {rec.error or 'unknown error'}")

    registry = PluginRegistry(valid, logger, core_tool_names)
    registry._all_records = all_records
    failed_count = len(all_records) - len(valid)
    logger(f"Plugins: {len(valid)} loaded, {failed_count} failed")
    return registry
