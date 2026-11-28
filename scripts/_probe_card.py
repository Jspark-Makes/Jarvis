"""Scratch probe: what does the aircraft card look like in the live DOM?"""
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QTimer
# QtWebEngine must be imported BEFORE a QCoreApplication exists, or the import
# fails with "must be imported or Qt.AA_ShareOpenGLContexts must be set".
# ui.py satisfies this by importing it at module scope; a probe that builds its
# own QApplication first does not.
from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
from PyQt6.QtWidgets import QApplication

# Same pattern the working smoke scripts use.
app = QApplication(sys.argv)
spec = spec_from_file_location("jarvis_hud_probe", ROOT / "ui.py")
hud = module_from_spec(spec)
sys.modules[spec.name] = hud
spec.loader.exec_module(hud)

window = hud.MainWindowWeb("")
window.show()

window.eval_js("window.activateView('quakes'); 1")

SCRIPT = """
(function(){
  var c = document.getElementById('aircraftCard');
  var info = {activeView: (typeof activeView !== 'undefined' ? activeView : 'undef'),
              hasQuakesPanel: typeof views !== 'undefined' ? !!views.quakes : 'no views',
              workspaceChars: (document.querySelector('.workspace') || {}).innerHTML ? document.querySelector('.workspace').innerHTML.length : -1};
  if (typeof c === 'undefined') c = null;
  var out = {exists: !!c, hidden: c ? c.hidden : null};
  if (c && c.parentElement) out.parent = c.parentElement.className;
  var r = document.getElementById('acRoute');
  out.route = r ? r.textContent : 'MISSING';
  try { out.dataLen = _aircraft.data.length; } catch (e) { out.dataLen = 'err:' + e.message; }
  try {
    var rec = {callsign: 'SWR123', id: 'x', country: 'CH', lat: 47, lon: 8,
               alt_m: 1000, alt_ft: 3281, speed_kn: 400, heading: 90,
               phase: 'climbing', on_ground: false, operator: 'Swiss',
               operator_is_guess: true, trail: []};
    _aircraft.data = [rec];
    showAircraftCard(rec, 100, 100);
    out.afterHidden = c.hidden;
    out.afterRoute = document.getElementById('acRoute').textContent;
    out.afterOperator = document.getElementById('acOperator').textContent;
  } catch (e) { out.cardError = e.message; }
  out.info = info;
  return JSON.stringify(out);
})()
"""


def probe():
    window.page.runJavaScript(SCRIPT, lambda value: (print("RESULT:", value), app.quit()))


QTimer.singleShot(4500, probe)
QTimer.singleShot(15000, app.quit)
app.exec()
