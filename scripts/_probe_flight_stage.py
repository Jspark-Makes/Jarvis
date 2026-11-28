"""Bisect which step of smoke_flights.py kills the process."""
import json
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401 - before QApplication
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

spec = spec_from_file_location("flight_probe_hud", ROOT / "ui.py")
hud = module_from_spec(spec)
sys.modules["flight_probe_hud"] = hud
app = QApplication(sys.argv)
spec.loader.exec_module(hud)

window = hud.MainWindowWeb("")
window.show()

STEPS = []
SAMPLE = {"count": 1, "updated_at": 0, "error": None, "caption": "test",
          "aircraft": [{"id": "a", "callsign": "T1", "country": "X", "lat": 47.0,
                        "lon": 8.0, "alt_m": 1000, "alt_ft": 3281, "speed_kn": 100,
                        "heading": 90, "phase": "level", "on_ground": False,
                        "operator": None, "operator_is_guess": False, "trail": []}]}


def log(text):
    print("STEP:", text, flush=True)


def run_js(script, label):
    log(label)
    window.page.runJavaScript(script, lambda value: print("  ->", label, "=", value, flush=True))


def s1():
    log("view catalogue")
    run_js("JSON.stringify({hasViews: typeof views, count: (typeof views==='object'?Object.keys(views).length:-1),"
           " quakes: (typeof views==='object' ? (!!views.quakes) : 'n/a'),"
           " keys: (typeof views==='object' ? Object.keys(views).join(',') : '')})", "catalogue")
    run_js("try { activateView('quakes'); 'ok:' + activeView } catch(e) { 'THREW: ' + e.message + ' | ' + (e.stack||'').split('\\n')[1] }",
           "activateView result")
    QTimer.singleShot(1500, s2)


def s2():
    run_js("JSON.stringify({view: (typeof activeView==='undefined'?'undef':activeView),"
           " paneClass: (document.querySelector('.workspace')||{}).className,"
           " workspaceChars: ((document.querySelector('.workspace')||{}).innerHTML||'').length,"
           " hasWrap: !!document.querySelector('.globe-wrap'),"
           " hasCesium: !!document.getElementById('cesiumContainer'),"
           " cesiumGlobal: typeof Cesium,"
           " bodySnippet: ((document.querySelector('.workspace')||{}).innerHTML||'').slice(0,180)})",
           "view after activate")
    QTimer.singleShot(800, s3)


def s3():
    log("satellite mode + init")
    run_js("try { setGlobeMode('satellite'); 'mode=' + _globe.mode + ' viewer=' + !!_globe.viewer }"
           " catch(e) { 'THREW: ' + e.message }", "setGlobeMode")
    QTimer.singleShot(3500, s4)


def s4():
    run_js("JSON.stringify({mode: _globe.mode, viewer: !!_globe.viewer, ready: _globe.ready,"
           " failed: _globe.failed,"
           " container: !!document.getElementById('cesiumContainer'),"
           " openModal: typeof openModal, activateView: typeof activateView,"
           " userAgentHasWebGL: (document.createElement('canvas').getContext('webgl2') ? 'webgl2' : (document.createElement('canvas').getContext('webgl') ? 'webgl1' : 'NONE'))})",
           "globe state")
    QTimer.singleShot(800, s5)


def s5():
    log("push sample via pySetAircraft")
    window.eval_js("window.pySetAircraft(%s); 1" % json.dumps(SAMPLE))
    QTimer.singleShot(1200, s6)


def s6():
    run_js("_aircraft.data.length + '/' + (_aircraft.points ? _aircraft.points.length : 'none')",
           "aircraft state")
    QTimer.singleShot(800, done)


def done():
    log("DONE")
    app.quit()


QTimer.singleShot(3500, s1)
QTimer.singleShot(25000, app.quit)
app.exec()
