"""Read-only probe: can every plugin in plugins/ be imported and called?

Does not load, enable or modify anything. Imports each module, checks for the
PLUGIN dict and a callable run(), and reports failures with the exception.
"""
import glob
import importlib
import pathlib
import sys
import traceback

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

ok, bad = [], []
for path in sorted(glob.glob("plugins/*.py")):
    name = pathlib.Path(path).stem
    if name.startswith("__"):
        continue
    try:
        mod = importlib.import_module("plugins." + name)
        if not isinstance(getattr(mod, "PLUGIN", None), dict):
            bad.append((name, "no PLUGIN dict"))
        elif not callable(getattr(mod, "run", None)):
            bad.append((name, "no callable run()"))
        else:
            ok.append(name)
    except Exception as exc:
        bad.append((name, f"{type(exc).__name__}: {exc}"))

print(f"IMPORTABLE & CALLABLE: {len(ok)}")
print(f"BROKEN: {len(bad)}")
for n, reason in bad:
    print(f"  BAD {n} -> {reason}")
