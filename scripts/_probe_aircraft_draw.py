"""Does the live-aircraft layer actually draw onto the Cesium globe?"""
import json
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401 - before QApplication
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

spec = spec_from_file_location("aircraft_probe_hud", ROOT / "ui.py")
hud = module_from_spec(spec)
sys.modules["aircraft_probe_hud"] = hud
app = QApplication(sys.argv)
spec.loader.exec_module(hud)

window = hud.MainWindowWeb("")
window.show()

SAMPLE = {
    "count": 3, "updated_at": 0, "error": None,
    "caption": "Live positions from OpenSky state vectors.",
    "aircraft": [
        {"id": "a", "callsign": "SWR123", "country": "CH", "lat": 47.0, "lon": 8.0,
         "alt_m": 10000, "alt_ft": 32808, "speed_kn": 450, "heading": 90,
         "phase": "climbing", "on_ground": False, "operator": "Swiss",
         "operator_is_guess": True, "trail": [[46.8, 7.7], [46.9, 7.9], [47.0, 8.0]]},
        {"id": "b", "callsign": "DLH400", "country": "DE", "lat": 50.0, "lon": 8.7,
         "alt_m": 11000, "alt_ft": 36089, "speed_kn": 480, "heading": 45,
         "phase": "level", "on_ground": False, "operator": None,
         "operator_is_guess": False, "trail": []},
        {"id": "c", "callsign": "", "country": "X", "lat": 41.0, "lon": 29.0,
         "alt_m": None, "alt_ft": None, "speed_kn": None, "heading": None,
         "phase": "unknown", "on_ground": True, "operator": None,
         "operator_is_guess": False, "trail": []},
    ],
}


def at(delay, fn):
    QTimer.singleShot(delay, fn)


def s1():
    print("STEP activate", flush=True)
    window.page.runJavaScript("activateView('quakes'); activeView", s2)


def s2(value):
    print("STEP active:", value, flush=True)
    at(1500, s3)


def s3():
    print("STEP read pre-push", flush=True)
    window.page.runJavaScript(
        "JSON.stringify({mode: _globe.mode, viewer: !!_globe.viewer, ready: _globe.ready,"
        " failed: _globe.failed, cesium: typeof Cesium, hasWrap: !!document.querySelector('.globe-wrap'),"
        " hasContainer: !!document.getElementById('cesiumContainer'),"
        " activeView: (typeof activeView==='undefined'?'undef':activeView)})", s3b)


def s3b(value):
    print("PRE-PUSH:", value, flush=True)
    payload = json.dumps(SAMPLE)
    window.page.runJavaScript(
        "(function(){ try { window.pySetAircraft(%s); return 'OK data=' + _aircraft.data.length; }"
        " catch(e) { return 'THREW: ' + e.message + ' @' + (e.stack||'').split('\\n')[1]; } })()" % payload,
        lambda v: (print("PUSH:", v, flush=True), at(2500, s4)))


def s4():
    print("STEP simple read", flush=True)
    window.page.runJavaScript("1 + 1", lambda v: (print("MATH:", v, flush=True), s4b()))


def s4b():
    print("STEP read points", flush=True)
    window.page.runJavaScript(
        "(function(){ try { return 'points=' + (_aircraft.points ? _aircraft.points.length : 'none'); }"
        " catch(e) { return 'ERR:' + e.message; } })()",
        lambda v: (print("POINTS:", v, flush=True), s4c()))


def s4c():
    print("STEP read dom", flush=True)
    window.page.runJavaScript(
        "(function(){ try {"
        " var c = document.getElementById('globeAircraftCount');"
        " var cap = document.getElementById('globeAircraftCaption');"
        " return 'count=' + (c ? c.textContent : 'none') + ' cap=' + (cap ? cap.textContent.length : -1);"
        " } catch(e) { return 'ERR:' + e.message; } })()",
        lambda v: (print("DOM:", v, flush=True), s5(v)))


def s5(value):
    at(300, s6)


def s6():
    window.page.runJavaScript(
        "(function(){ var r=_aircraft.data[0]; showAircraftCard(r, 400, 300);"
        " var c=document.getElementById('aircraftCard');"
        " return JSON.stringify({hidden: c.hidden, route: document.getElementById('acRoute').textContent,"
        " operator: document.getElementById('acOperator').textContent}); })()", s7)


def s7(value):
    print("CARD:", value, flush=True)
    app.quit()


# index.html ends with an unconditional `activateView('chat')`, so anything
# the probe does before that line runs is discarded. Wait for the page to be
# genuinely interactive rather than guessing at a delay.
def wait_ready():
    window.page.runJavaScript(
        "(typeof activeView !== 'undefined' && typeof _globe === 'object' "
        "&& !!document.getElementById('homePanelNavigator')) ? 1 : 0",
        lambda value: (s1() if value == 1 else QTimer.singleShot(500, wait_ready)))


QTimer.singleShot(1500, wait_ready)
at(30000, app.quit)
app.exec()
