# Sandboxed Python execution for JARVIS.




























from __future__ import annotations
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

# Imports a script may use. All pure computation or text handling.
ALLOWED_IMPORTS = {
    "math", "cmath", "statistics", "random", "decimal", "fractions",
    "json", "csv", "re", "string", "textwrap", "unicodedata", "difflib",
    "datetime", "calendar", "time", "itertools", "functools", "operator",
    "collections", "heapq", "bisect", "array", "copy", "enum", "dataclasses",
    "typing", "uuid", "hashlib", "hmac", "base64", "binascii", "struct",
    "codecs", "html", "io", "pprint",
}

# Builtins a script may call. `open` is absent deliberately: data goes in and
# out as strings, so the script never needs a file handle.
ALLOWED_BUILTINS = {
    "abs", "all", "any", "ascii", "bin", "bool", "bytearray", "bytes",
    "callable", "chr", "complex", "dict", "divmod", "enumerate", "filter",
    "float", "format", "frozenset", "getattr", "hasattr", "hash", "hex",
    "id", "int", "isinstance", "issubclass", "iter", "len", "list", "map",
    "max", "min", "next", "oct", "ord", "pow", "print", "range", "repr",
    "reversed", "round", "set", "setattr", "slice", "sorted", "str", "sum",
    "tuple", "type", "zip",
}

# Names that reach into the interpreter itself. Any of these is how a script
# climbs from "compute something" to "control the process".
_BLOCKED_NAMES = {
    "__import__", "__builtins__", "__globals__", "__subclasses__", "__bases__",
    "__mro__", "__class__", "__code__", "__closure__", "__func__", "__self__",
    "__dict__", "__getattribute__", "__reduce__", "__reduce_ex__",
    "__subclasshook__", "__loader__", "__spec__", "__module__",
}
_BLOCKED_CALLS = {"eval", "exec", "compile", "open", "__import__", "input",
                  "breakpoint", "globals", "locals", "vars", "dir", "exit", "quit"}

# JOBOBJECT_EXTENDED_LIMIT_INFORMATION limit flags. Values taken from winnt.h
# and each confirmed by an API probe on Windows 11 before being relied on.
JOB_OBJECT_LIMIT_JOB_TIME = 0x004
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000


class SandboxRejected(Exception):
    "Raised when a program fails the static gate, before it is executed."


@dataclass
class SandboxResult:
    ok: bool
    output: str = ""
    error: str = ""
    duration_ms: float = 0.0
    rejected: bool = False


class _Gate(ast.NodeVisitor):
    # Static gate.
    #
    # The call check works on *bound names*, not on the call site alone. A
    # script that does `from datetime import date` then `date(...)` is calling an
    # imported class, which is legitimate; only names the script never bound to
    # an allowed import (or to an allowed builtin) are refused. Tracking
    # bindings is what keeps the gate strict without rejecting ordinary code.

    def __init__(self) -> None:
        self.problems: list[str] = []
        self.bound: set[str] = set()

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            root = alias.name.split(".")[0]
            if root not in ALLOWED_IMPORTS:
                self.problems.append(f"import of '{alias.name}' is not allowed")
            else:
                # `import datetime` binds `datetime`; `import a.b as c` binds `c`.
                self.bound.add(alias.asname or root)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        if module.split(".")[0] not in ALLOWED_IMPORTS and module not in ALLOWED_IMPORTS:
            self.problems.append(f"import from '{module or '?'}' is not allowed")
        else:
            for alias in node.names:
                if alias.name == "*":
                    self.problems.append("wildcard imports are not allowed")
                else:
                    self.bound.add(alias.asname or alias.name)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.bound.add(node.name)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.bound.add(node.name)
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.bound.add(node.name)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._bind_target(target)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._bind_target(node.target)
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self._bind_target(node.target)
        self.generic_visit(node)

    def visit_With(self, node: ast.With) -> None:
        for item in node.items:
            if item.optional_vars is not None:
                self._bind_target(item.optional_vars)
        self.generic_visit(node)

    def visit_comprehension(self, node: ast.comprehension) -> None:
        self._bind_target(node.target)
        self.generic_visit(node)

    def _bind_target(self, target) -> None:
        if isinstance(target, ast.Name):
            self.bound.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                self._bind_target(element)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in _BLOCKED_NAMES:
            self.problems.append(f"attribute '{node.attr}' is not allowed")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in _BLOCKED_NAMES:
            self.problems.append(f"name '{node.id}' is not allowed")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name):
            name = node.func.id
            if name in _BLOCKED_CALLS:
                self.problems.append(f"call to '{name}' is not allowed")
            elif name not in ALLOWED_BUILTINS and name not in self.bound:
                self.problems.append(
                    f"call to '{name}' is not allowed (it is not a permitted "
                    f"builtin, an allowed import, or a function defined here)")
        self.generic_visit(node)


def screen(code: str) -> list[str]:
    "Return a list of policy violations. Empty means the program passed."
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"syntax error on line {exc.lineno}: {exc.msg}"]
    gate = _Gate()
    gate.visit(tree)
    return gate.problems


class _JobObject:
    """Kernel-enforced CPU and memory ceiling, Windows only.

    A child cannot leave a job it was assigned to and cannot raise its own
    limits, so the ceiling holds even if the script finds a way to ask nicely.
    Without it, `while True: pass` would run until the wall-clock timeout and a
    memory-hungry loop could thrash the machine first.
    """

    def __init__(self, cpu_seconds: int = 10, memory_mb: int = 512) -> None:
        self.handle = None
        self._kernel32 = None
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            class IO_COUNTERS(ctypes.Structure):
                _fields_ = [(n, ctypes.c_ulonglong) for n in (
                    "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

            class BASIC_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                    ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.POINTER(ctypes.c_ulong)),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD),
                ]

            class EXTENDED_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", BASIC_LIMIT),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            # Every one of these calls takes or returns a HANDLE, which is a
            # 64-bit pointer on x64. Without explicit argtypes/restype ctypes
            # assumes C int and silently truncates the handle to 32 bits, which
            # is how assign() once reported success while doing nothing.
            kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            kernel32.CreateJobObjectW.restype = wintypes.HANDLE
            kernel32.SetInformationJobObject.argtypes = [
                wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            kernel32.SetInformationJobObject.restype = wintypes.BOOL
            kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.CreateJobObjectW(None, None)
            if not handle:
                return
            info = EXTENDED_LIMIT()
            info.BasicLimitInformation.PerJobUserTimeLimit = cpu_seconds * 10_000_000
            # Constants verified against winnt.h by probe, not recalled:
            #   JOB_OBJECT_LIMIT_JOB_TIME          = 0x004  -> PerJobUserTimeLimit
            #   JOB_OBJECT_LIMIT_JOB_MEMORY        = 0x200  -> JobMemoryLimit
            #   JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
            # An earlier version used 0x100 for memory, which is
            # PROCESS_MEMORY and must pair with ProcessMemoryLimit. The kernel
            # rejected the mismatch with ERROR_INVALID_PARAMETER (87) while the
            # code reported success, so the cap silently never applied.
            info.BasicLimitInformation.LimitFlags = (
                JOB_OBJECT_LIMIT_JOB_TIME
                | JOB_OBJECT_LIMIT_JOB_MEMORY
                | JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            )
            info.JobMemoryLimit = memory_mb * 1024 * 1024
            # Pass a typed pointer, not byref(). With a c_void_p argtype, ctypes
            # converts byref() to a plain integer and the kernel receives a
            # buffer with LimitFlags still zero, so the call reports success
            # while enforcing nothing. A cast pointer keeps the real struct.
            ok = kernel32.SetInformationJobObject(
                handle, 9,
                ctypes.cast(ctypes.byref(info), ctypes.c_void_p),
                ctypes.sizeof(info))
            if not ok:
                error = ctypes.get_last_error()
                log.warning("Job Object limits not applied (%s): %s", error,
                            ctypes.FormatError(error) if error else "unknown")
                kernel32.CloseHandle(handle)
                return
            self._kernel32 = kernel32
            self.handle = handle
        except Exception:
            self.handle = None

    def assign(self, process) -> bool:
        # Attach the child to this job. Returns False if the kernel refused.
        #
        # Windows already puts a child inside a job on some builds, and a
        # process may belong to exactly one job, so this can fail with
        # ACCESS_DENIED. That is reported rather than swallowed: a memory cap
        # that is not actually attached is worse than no cap, because it is
        # trusted.
        if not self.handle or sys.platform != "win32":
            return False
        try:
            ok = self._kernel32.AssignProcessToJobObject(self.handle, process._handle)
            if not ok:
                import ctypes
                error = ctypes.get_last_error()
                log.warning("Job Object assignment failed (%s): %s", error,
                            ctypes.FormatError(error) if error else "unknown")
            return bool(ok)
        except Exception:
            log.exception("Job Object assignment raised")
            return False
    def close(self) -> None:
        if self.handle and sys.platform == "win32":
            try:
                self._kernel32.CloseHandle(self.handle)
            except Exception:
                pass
            self.handle = None


_PREAMBLE = (
    "try:\n"
    "    import socket as _socket\n"
    "    def _blocked(*_a, **_k):\n"
    "        raise OSError('network access is disabled inside the sandbox')\n"
    "    _socket.socket = _blocked\n"
    "    _socket.create_connection = _blocked\n"
    "    _socket.socketpair = _blocked\n"
    "except Exception:\n"
    "    pass\n"
)


def run_python(code: str, timeout: int = 10, memory_mb: int = 512) -> SandboxResult:
    """Run model-authored Python in a locked-down child process.

    A rejected program never reaches execution, so `error` is always safe to
    show to the user and to hand back to the model for a retry.
    """
    if not code or not code.strip():
        return SandboxResult(False, "", "no code was provided", rejected=True)

    violations = screen(code)
    if violations:
        return SandboxResult(False, "", "rejected before running: "
                             + "; ".join(violations[:5]), rejected=True)

    scratch = Path(tempfile.mkdtemp(prefix="jarvis_sandbox_"))
    script = scratch / "_task.py"
    script.write_text(_PREAMBLE + code, encoding="utf-8")

    # Nothing from the parent environment is passed through except what the
    # interpreter needs to start. No API keys, no tokens, no proxy settings.
    clean_env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "TEMP": str(scratch),
        "TMP": str(scratch),
    }

    job = _JobObject(cpu_seconds=max(2, timeout - 1), memory_mb=memory_mb)
    started = time.monotonic()
    try:
        creationflags = 0x08000000 if sys.platform == "win32" else 0  # no console flash
        process = subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", str(script)],
            cwd=str(scratch),
            env=clean_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )
        job.assign(process)

        timed_out = False
        try:
            stdout_data, stderr_data = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
            try:
                stdout_data, stderr_data = process.communicate(timeout=5)
            except Exception:
                stdout_data, stderr_data = b"", b""

        duration = (time.monotonic() - started) * 1000
        out = stdout_data.decode("utf-8", errors="replace").strip()
        err = stderr_data.decode("utf-8", errors="replace").strip()

        if timed_out:
            return SandboxResult(False, out, f"stopped after {timeout}s", duration_ms=duration)
        if process.returncode != 0:
            return SandboxResult(False, out, err or f"exit code {process.returncode}",
                                 duration_ms=duration)
        return SandboxResult(True, out, "", duration_ms=duration)
    except Exception as exc:
        return SandboxResult(False, "", f"the sandbox itself failed: {exc}")
    finally:
        job.close()
        shutil.rmtree(scratch, ignore_errors=True)


def run_in_background(code: str, timeout: int = 10, callback=None) -> dict:
    "Non-blocking wrapper; `callback` receives the SandboxResult."
    box: dict = {}

    def worker():
        result = run_python(code, timeout=timeout)
        box["result"] = result
        if callback:
            try:
                callback(result)
            except Exception:
                pass

    threading.Thread(target=worker, daemon=True, name="python-eval").start()
    return box
