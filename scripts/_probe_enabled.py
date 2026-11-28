"""Read-only: what does the loader ACTUALLY declare to the model right now?"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.plugin_loader import discover_plugins

reg = discover_plugins(Path("plugins"), set(), logger=lambda m: print("LOADER:", m))
decls = reg.get_tool_declarations()
print(f"DECLARED TO MODEL: {len(decls)}")
for name in sorted(d["name"] for d in decls):
    print(f"  + {name}")
print("--- UI LIST (disabled ones) ---")
for rec in reg.list_for_ui():
    if not rec["enabled"]:
        print(f"  OFF {rec['name']:<24} valid={rec['valid']} err={rec['error']}")
