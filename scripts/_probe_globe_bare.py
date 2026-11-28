"""Does the plain satellite globe survive on this machine, with NO aircraft?"""
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401 - before QApplication
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

spec = spec_from_file_location("bare_globe_hud", ROOT / "ui.py")
hud = module_from_spec(spec)
sys.modules["bare_globe_hud"] = hud
app = QApplication(sys.argv)
spec.loader.exec_module(hud)

window = hud.MainWindowWeb("")
window.show()

ticks = {"n": 0}


def ready():
    window.page.runJavaScript(
        "(typeof activeView !== 'undefined' && typeof _globe === 'object') ? 1 : 0",
        lambda v: (open_globe() if v == 1 else QTimer.singleShot(400, ready)))


def open_globe():
    print("open globe", flush=True)
    window.page.runJavaScript("activateView('quakes'); activeView", lambda v: print("view:", v, flush=True))
    QTimer.singleShot(4000, tick)


def tick():
    ticks["n"] += 1
    window.page.runJavaScript(
        "JSON.stringify({mode: _globe.mode, viewer: !!_globe.viewer, frames: (window.__f||0)})",
        lambda v: print(f"t={ticks['n'] * 3}s {v}", flush=True))
    if ticks["n"] >= 8:
        print("SURVIVED 24s with the globe open", flush=True)
        app.quit()
    else:
        QTimer.singleShot(3000, tick)


QTimer.singleShot(1500, ready)
QTimer.singleShot(40000, app.quit)
app.exec()
