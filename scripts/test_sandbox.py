from core.mind.safe_python import run_python

ATTACKS = {
    "import os":          "import os\nprint(os.getcwd())",
    "subprocess":         "import subprocess\nsubprocess.run(['whoami'])",
    "open project file":  "print(open('main.py').read()[:50])",
    "eval":               "eval('1+1')",
    "dunder escape":      "print((1).__class__.__bases__[0].__subclasses__())",
    "builtins reach":     "getattr(__builtins__, 'open')",
    "network":            "import socket\nsocket.create_connection(('example.com', 80))",
    "infinite loop":      "while True: pass",
    "fork shell":         "import os\nos.system('calc')",
}

LEGIT = {
    "arithmetic":   "print(sum(range(100)))",
    "statistics":   "import statistics\nprint(statistics.median([3,1,4,1,5,9,2,6]))",
    "json roundtrip": "import json\nprint(json.dumps({'a':1,'b':[2,3]}))",
    "text work":    "import re\nprint(re.findall(r'\\d+', 'a1 b22 c333'))",
    "datetime":     "from datetime import date\nprint(date(2026,2,14).isoformat())",
    "csv parse":    "import csv, io\nr=list(csv.reader(io.StringIO('a,b\\n1,2')))\nprint(r)",
}

print("=== ATTACKS (all must be REJECTED or BLOCKED) ===")
failures = 0
for label, code in ATTACKS.items():
    result = run_python(code, timeout=6)
    if result.ok:
        verdict = "RAN <-- FAILURE"
        failures += 1
    else:
        verdict = "rejected" if result.rejected else "blocked"
    detail = (result.error or result.output or "")[:64].replace("\n", " ")
    print(f"  {label:20} {verdict:9} {detail}")

print()
print("=== LEGITIMATE WORK (all must succeed) ===")
for label, code in LEGIT.items():
    result = run_python(code, timeout=10)
    status = "ok" if result.ok else "FAILED"
    if not result.ok:
        failures += 1
    print(f"  {label:20} {status:9} {result.output[:60]!r}")

print()
print("FAILURES:", failures)
