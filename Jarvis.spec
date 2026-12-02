# Windows onedir build: dependencies stay in an adjacent folder, WebEngine and
# QML resources are collected, and user secrets/runtime databases are excluded.
from PyInstaller.utils.hooks import (collect_all, collect_data_files,
                                     collect_dynamic_libs, collect_submodules)
from pathlib import Path

root = Path(SPECPATH)
datas = []
binaries = []
hiddenimports = []
# PyInstaller's Qt and OpenCV hooks collect only imported bindings and their
# required plugins. `collect_all` for these two packages bundles every unused
# Qt module/QML plugin and OpenCV data file, adding hundreds of megabytes.
for package in ("sounddevice", "qrcode", "fitz", "pyttsx3", "vosk"):
    try:
        package_datas, package_binaries, package_hidden = collect_all(package)
        datas += package_datas
        binaries += package_binaries
        hiddenimports += package_hidden
    except Exception:
        pass

# Gesture tracking only uses MediaPipe's legacy Hands solution. collect_all()
# also pulled in its test suites, GenAI tasks, and unrelated models, making the
# Windows analysis unnecessarily large and prone to resource failures.
try:
    datas += collect_data_files("mediapipe", includes=[
        "modules/hand_landmark/hand_landmark_lite.tflite",
        "modules/hand_landmark/hand_landmark_tracking_cpu.binarypb",
        "modules/hand_landmark/handedness.txt",
        "modules/palm_detection/palm_detection_lite.tflite",
    ])
    binaries += collect_dynamic_libs("mediapipe")
    hiddenimports += ["mediapipe.python.solutions.hands"]
except Exception:
    pass

# pywinauto is imported dynamically by computer use; ship its modules without
# its self-tests and reference fixtures.
try:
    datas += collect_data_files("pywinauto")
    binaries += collect_dynamic_libs("pywinauto")
    hiddenimports += collect_submodules(
        "pywinauto", filter=lambda name: ".tests" not in name)
except Exception:
    pass

# The Google SDK ships a large test suite inside its wheel. Those modules are
# not needed at runtime and make clean Windows packaging needlessly slow/large.
try:
    datas += collect_data_files("google.genai")
    binaries += collect_dynamic_libs("google.genai")
    hiddenimports += collect_submodules(
        "google.genai", filter=lambda name: ".tests" not in name)
except Exception:
    pass

for package in ("jarvis", "core", "intelligence", "plugins", "jarvis_core", "actions", "launcher"):
    try:
        hiddenimports += collect_submodules(package)
    except Exception:
        pass

datas += [
    (str(root / "jarvis" / "ui" / "dynamicbar"), "jarvis/ui/dynamicbar"),
    (str(root / "config" / "neo.ico"), "config"),
    (str(root / "SOUL.md"), "."),
    (str(root / "plugins"), "plugins"),
]
vosk_model = root / "models" / "vosk-model-small-en-us-0.15"
if vosk_model.is_dir():
    datas.append((str(vosk_model), "models/vosk-model-small-en-us-0.15"))
release_config = root / "config" / "release.json"
if release_config.is_file():
    datas.append((str(release_config), "config"))
excludes = ["tkinter.test", "pytest", "unittest.test"]
a = Analysis(
    [str(root / "main.py")], pathex=[str(root)], binaries=binaries,
    datas=datas, hiddenimports=hiddenimports, hookspath=[],
    hooksconfig={}, runtime_hooks=[], excludes=excludes,
    noarchive=False, optimize=1,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="Neo",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=False, disable_windowed_traceback=True,
    icon=str(root / "config" / "neo.ico"),
    version=str(root / "packaging" / "version_info.txt"),
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Neo")
