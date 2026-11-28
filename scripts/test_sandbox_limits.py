from core.mind.safe_python import run_python, _JobObject

print("=== Windows Job Object, verified against the kernel ===")
job = _JobObject(cpu_seconds=3, memory_mb=256)
print("  job created:", job.handle is not None)
job.close()

print()
print("=== resource caps actually enforced ===")
cases = [
    ("memory cap (3GB alloc)", "x = bytearray(3*1024*1024*1024)\nprint('allocated', len(x))", 20),
    ("cpu cap (tight loop)",   "n=0\nwhile True:\n    n+=1", 15),
    ("wall-clock timeout",     "import time\ntime.sleep(600)", 6),
]
for label, code, limit in cases:
    result = run_python(code, timeout=limit, memory_mb=256)
    killed = "KILLED" if not result.ok else "RAN <-- problem"
    detail = (result.error or "").splitlines()[-1][:60] if result.error else ""
    print(f"  {label:24} {killed:8} {detail}")

print()
print("=== escape attempts still blocked ===")
attacks = [
    ("import os",      "import os\nprint(os.getcwd())"),
    ("open file",      "print(open('main.py').read()[:20])"),
    ("dunder climb",   "print((1).__class__.__bases__)"),
    ("fork shell",     "import os\nos.system('calc')"),
]
for label, code in attacks:
    result = run_python(code, timeout=6)
    verdict = "rejected" if result.rejected else ("blocked" if not result.ok else "RAN <-- problem")
    print(f"  {label:24} {verdict}")

print()
print("=== legitimate work still runs ===")
for label, code in [("arithmetic", "print(sum(range(100)))"),
                    ("statistics", "import statistics\nprint(statistics.median([3,1,4,1,5]))"),
                    ("datetime",   "from datetime import date\nprint(date(2026,2,14).isoformat())")]:
    result = run_python(code, timeout=10)
    print(f"  {label:24} {'ok' if result.ok else 'FAILED'}  {result.output[:40]!r}")
