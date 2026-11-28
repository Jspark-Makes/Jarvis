"Register Win+J briefly to report the real Windows API result."""
import ctypes
import ctypes.wintypes as wt
import threading
import time
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GetCurrentThreadId.restype = wt.DWORD
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
user32.RegisterHotKey.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
result = {}
ready = threading.Event()

def worker():
    tid = kernel32.GetCurrentThreadId()
    msg = wt.MSG()
    user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
    ok = bool(user32.RegisterHotKey(None, 0xB00B, 0x8 | 0x4000, 0x4A))
    result.update(tid=tid, registered=ok, error=ctypes.get_last_error())
    ready.set()
    if ok:
        user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
        user32.UnregisterHotKey(None, 0xB00B)

thread = threading.Thread(target=worker, daemon=True)
thread.start()
ready.wait(3)
print(result)
if result.get("registered"):
    user32.PostThreadMessageW(result["tid"], 0x12, 0, 0)
    thread.join(1)
time.sleep(0.05)
