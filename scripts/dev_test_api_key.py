import ast, io, sys
import json
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.exceptions import ConfigError
# Import just the two functions under test, without importing the heavy module
# (which pulls in plugins/audio/etc). Extract their source and exec in a ns.
# Resolve main.py from this file's location, not the CWD, so the script works
# when run from anywhere (it lives in scripts/ now, not the project root).
_MAIN = Path(__file__).resolve().parent.parent / "main.py"
src = io.open(_MAIN, encoding="utf-8").read()
tree = ast.parse(src, str(_MAIN))

wanted = {"_get_api_key"}
seg = []
for node in tree.body:
    if isinstance(node, ast.FunctionDef) and node.name in wanted:
        if node.decorator_list:
            continue
        seg.append(ast.get_source_segment(src, node))

test_dir = Path(tempfile.mkdtemp(prefix="jarvis_key_test_"))
empty_config = test_dir / "empty.json"
sample_config = test_dir / "sample.json"
sample_config.write_text(json.dumps({"gemini_api_key": "PASTE_YOUR_KEY_HERE"}), encoding="utf-8")
ns = {"json": json, "ConfigError": ConfigError, "API_CONFIG_PATH": empty_config}
exec("\n\n".join(seg), ns)

fn = ns["_get_api_key"]

print("--- test 1: real config (empty key) should RAISE ---")
try:
    print("  returned:", repr(fn()))
except RuntimeError as e:
    print("  RuntimeError OK:", str(e)[:80])

print("--- test 2: placeholder key should RAISE ---")
ns["API_CONFIG_PATH"] = sample_config
try:
    print("  returned:", repr(fn()))
except RuntimeError as e:
    print("  RuntimeError OK:", str(e)[:80])

print("--- test 3: missing file should RAISE ---")
ns["API_CONFIG_PATH"] = test_dir / "does_not_exist.json"
try:
    print("  returned:", repr(fn()))
except RuntimeError as e:
    print("  RuntimeError OK:", str(e)[:80])
