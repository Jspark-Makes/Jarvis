# -*- coding: utf-8 -*-
"""Tests for the JARVIS Dynamic Island shell (Qt side).

Covers:
- ``map_state`` canonical word mapping,
- ``IslandBridge`` property flows (status text, log override, audio level,
  mute, pending, greeting, notification, expanded),
- the island's QML-facing slots routing to the shell,
- ``IslandHotkey``'s Win32 constants,
- the bridge ``handle_event`` mirror incl. confirm.show -> notification,
- the floating panel bridges against REAL backend response shapes
  (chat.send, agents, telemetry, flights.status, ui.plugins),
- the full ``IslandShell`` on the offscreen platform: show -> QML Ready,
  greeting from real prefs, panels opened by menu.

Nothing is ever shown to the user: everything runs hidden/offscreen.
"""
import os
import sys
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QSettings                             # noqa: E402
from PySide6.QtGui import QGuiApplication                        # noqa: E402

_app = QGuiApplication.instance() or QGuiApplication([])

from jarvis.ui.nexus import island, panels                       # noqa: E402


class _ShellStub:
    """Minimal shell double: IslandBridge slots call exactly these."""

    def __init__(self):
        self.calls = []

    def send_text(self, text):
        self.calls.append(("text", text))

    def send_chat(self, text):
        self.calls.append(("chat", text))

    def clear_chat(self):
        self.calls.append(("clear-chat",))

    def cycle_corner(self):
        self.calls.append(("corner",))

    def toggle_always_on_top(self):
        self.calls.append(("top",))

    def cycle_model(self):
        self.calls.append(("model",))

    def toggle_mic(self):
        self.calls.append(("mic",))

    def menu_action(self, kind):
        self.calls.append(("menu", kind))

    def toggle_expanded(self):
        self.calls.append(("expand",))

    def collapse(self):
        self.calls.append(("collapse",))

    def drag_press(self, x, y):
        self.calls.append(("dragpress", x, y))

    def drag_move(self, x, y):
        self.calls.append(("dragmove", x, y))

    def drag_release(self, x, y):
        self.calls.append(("dragrelease", x, y))


class _StubAPI:
    """Records submits; replies synchronously with scripted results."""

    def __init__(self, script=None):
        self.script = script or {}
        self.submitted = []

    def submit(self, method, payload, done):
        self.submitted.append((method, payload))
        result = self.script.get(method, {"ok": False,
                                          "error": method + " not scripted"})
        done(method, result)


def _bridge() -> island.IslandBridge:
    b = island.IslandBridge()
    b._shell_ref = _ShellStub()
    return b


def _position_settings_snapshot():
    settings = QSettings("JarvisNexus", "island")
    keys = ("pos", "corner", "screenName", "positionMode")
    return {key: (settings.contains(key), settings.value(key)) for key in keys}


def _restore_position_settings(snapshot):
    settings = QSettings("JarvisNexus", "island")
    for key, (exists, value) in snapshot.items():
        if exists:
            settings.setValue(key, value)
        else:
            settings.remove(key)
    settings.sync()


# ------------------------------------------------------------------- mapping
class TestMapState(unittest.TestCase):

    def test_aliases(self):
        self.assertEqual(island.map_state("LISTENED"), "LISTENING")
        self.assertEqual(island.map_state("CONNECTED"), "ONLINE")
        self.assertEqual(island.map_state("STARING"), "ONLINE")

    def test_known_state_prefixes(self):
        self.assertEqual(island.map_state("LISTENING_HARD"), "LISTENING")
        self.assertEqual(island.map_state("SPEAKING"), "SPEAKING")
        self.assertEqual(island.map_state("WORKING"), "WORKING")
        self.assertEqual(island.map_state("COMPLETED"), "SUCCESS")
        self.assertEqual(island.map_state("ERROR"), "ERROR")
        self.assertEqual(island.map_state("TASK"), "ONLINE")

    def test_idle_family(self):
        self.assertEqual(island.map_state("IDLE"), "IDLE")
        self.assertEqual(island.map_state("DISCONNECTED"), "IDLE")

    def test_empty_is_online(self):
        self.assertEqual(island.map_state(""), "ONLINE")
        self.assertEqual(island.map_state(None), "ONLINE")

    def test_unknown_is_online(self):
        self.assertEqual(island.map_state("WOBBLE"), "ONLINE")


class TestAnimationController(unittest.TestCase):

    def test_activity_survives_expansion_and_notification_transitions(self):
        states = []
        controller = island.AnimationController(states.append)
        controller.set_visible(True)
        controller.set_activity("LISTENING")
        controller.begin_transition(expanding=True)
        self.assertEqual(states[-1], "EXPANDING")
        controller.finish_transition()
        self.assertEqual(states[-1], "LISTENING")
        controller.set_notification(True)
        self.assertEqual(states[-1], "NOTIFICATION")
        controller.set_notification(False)
        self.assertEqual(states[-1], "LISTENING")

    def test_hidden_and_disabled_take_priority(self):
        states = []
        controller = island.AnimationController(states.append)
        controller.set_visible(True)
        controller.set_enabled(False)
        self.assertEqual(states[-1], "DISABLED")
        controller.set_enabled(True)
        controller.set_visible(False)
        self.assertEqual(states[-1], "HIDDEN")


# -------------------------------------------------------------------- bridge
class TestIslandBridge(unittest.TestCase):

    def test_defaults(self):
        b = _bridge()
        self.assertEqual(b.statusText, "NEO ONLINE")
        self.assertEqual(b.stateWord, "ONLINE")
        self.assertFalse(b.islandVisible)
        self.assertFalse(b.muted)
        self.assertFalse(b.pending)
        self.assertFalse(b.expanded)
        self.assertFalse(b.notifActive)

    def test_state_word_follows_note_state(self):
        b = _bridge()
        b.note_state("LISTENED")
        self.assertEqual(b.stateWord, "LISTENING")
        self.assertEqual(b.statusText, "NEO LISTENING")
        b.note_state("DISCONNECTED")
        self.assertEqual(b.stateWord, "IDLE")

    def test_log_line_overrides_status_then_expires(self):
        b = _bridge()
        b.note_log("Fetching flights…")
        self.assertEqual(b.statusText, "Fetching flights…")
        # past the 6-second window the pool word returns
        b._log_until = time.time() - 1
        b._recompute_status()
        self.assertEqual(b.statusText, "NEO ONLINE")

    def test_audio_level_is_sampled_and_clamped(self):
        b = _bridge()
        b.push_level(2.0)
        self.assertEqual(b.audioLevel, 1.0)
        b.push_level(0.0)
        self.assertAlmostEqual(b.audioLevel, 0.5, places=3)
        b.push_level(0.25)
        self.assertAlmostEqual(b.audioLevel, (1 + 0 + 0.25) / 3, places=3)

    def test_mute_and_pending_flags(self):
        b = _bridge()
        b.set_muted(True)
        self.assertTrue(b.muted)
        b.set_muted(False)
        self.assertFalse(b.muted)
        b.set_pending(True)
        self.assertTrue(b.pending)

    def test_greeting_and_accent(self):
        b = _bridge()
        b.set_greeting("Hello, GURU.")
        self.assertEqual(b.greeting, "Hello, GURU.")
        b.set_accent("#FF00AA")
        self.assertEqual(b.accent, "#FF00AA")
        b.set_accent("")
        self.assertEqual(b.accent, "#FF00AA")

    def test_notif_toggle(self):
        b = _bridge()
        b.show_notif("Approval ready", "step 3")
        self.assertTrue(b.notifActive)
        self.assertEqual(b.notifTitle, "Approval ready")
        self.assertEqual(b.notifDetail, "step 3")
        b.clear_notif()
        self.assertFalse(b.notifActive)
        b.clear_notif()          # idempotent
        self.assertFalse(b.notifActive)

    def test_slots_route_to_the_shell(self):
        b = _bridge()
        b.sendText("prime video on")
        b.sendChat("explain this screen")
        b.clearChat()
        b.cycleCorner()
        b.toggleAlwaysOnTop()
        b.cycleModel()
        b.toggleMic()
        b.menuAction("agents")
        b.toggleExpanded()
        b.collapse()
        b.dragPress(10, 10)
        b.dragMove(20, 20)
        b.dragRelease(20, 20)
        self.assertEqual(b._shell_ref.calls, [
            ("text", "prime video on"), ("chat", "explain this screen"),
            ("clear-chat",), ("corner",), ("top",), ("model",),
            ("mic",), ("menu", "agents"), ("expand",), ("collapse",),
            ("dragpress", 10.0, 10.0),
            ("dragmove", 20.0, 20.0), ("dragrelease", 20.0, 20.0)])

    def test_companion_state_property_tracks_mini_pill_and_assistant(self):
        b = _bridge()
        self.assertEqual(b.companionState, island.MINI)
        b.set_companion_state(island.PILL)
        self.assertEqual(b.companionState, island.PILL)
        self.assertFalse(b.expanded)
        b.set_companion_state(island.COMPACT)
        self.assertEqual(b.companionState, island.COMPACT)
        self.assertTrue(b.expanded)


# -------------------------------------------------------------------- hotkey
class TestIslandHotkey(unittest.TestCase):

    def test_win32_constants(self):
        self.assertEqual(island.WM_HOTKEY, 0x0312)
        self.assertEqual(island.VK_J, 0x4A)
        self.assertEqual(island.MOD_WIN, 0x0008)
        self.assertEqual(island.MOD_NOREPEAT, 0x4000)
        self.assertEqual(island.HOTKEY_ID, 0x4A1C09)


# -------------------------------------------------------------------- panels
class TestPanelBridges(unittest.TestCase):

    def test_chat_send_replies(self):
        api = _StubAPI({"chat.send": {"ok": True, "reply": "Done."}})
        cb = panels.ChatBridge(api.submit)
        cb.sendChat("open netflix")
        mains = [r.get("main") for r in cb._rows]
        self.assertIn("open netflix", mains)
        self.assertIn("Done.", mains)
        self.assertTrue(any(m == "chat.send" for m, _p in api.submitted))

    def test_chat_send_error_shown_verbatim(self):
        api = _StubAPI({"chat.send": {"ok": False, "error": "quota hit"}})
        cb = panels.ChatBridge(api.submit)
        cb.sendChat("hello")
        errors = [r for r in cb._rows if r.get("tone") == "#ffc2cb"]
        self.assertTrue(any("quota hit" in r.get("main", "") for r in errors))

    def test_agents_real_shape(self):
        api = _StubAPI({"agents": {"ok": True, "agents": [
            {"id": "scout", "name": "SCOUT", "state": "active"},
            {"id": "librarian", "name": "LIBRARIAN", "state": "idle"}]}})
        ab = panels.AgentsBridge(api.submit)
        self.assertEqual(ab._status, "2 DETECTED BY PROCESS SCAN")
        self.assertEqual(len(ab._rows), 2)
        self.assertEqual(ab._rows[0]["tone"], "#00E5FF")
        self.assertEqual(ab._rows[1]["tone"], "#8495a8")

        api2 = _StubAPI({"agents": {"ok": False, "error": "scan failed"}})
        ab2 = panels.AgentsBridge(api2.submit)
        self.assertEqual(ab2._status, "scan failed")
        self.assertEqual(ab2._rows, [])

    def test_system_meters(self):
        tel = {"cpu": 22, "ram_pct": 61.0, "ram_used": 4.7, "ram_total": 7.7,
               "net_down": 1.2, "net_up": 0.4,
               "battery": {"pct": 78, "plugged": False}, "temp_c": 62}
        api = _StubAPI({"telemetry": {"ok": True, "telemetry": tel}})
        sb = panels.SystemBridge(api.submit)
        self.assertEqual([m["name"] for m in sb._meters],
                         ["CPU", "RAM", "NET", "BATTERY", "TEMP"])
        net = next(m for m in sb._meters if m["name"] == "NET")
        self.assertEqual(net["pct"], 12)          # min(100, 1.2 * 10)

    def test_system_meters_without_telemetry(self):
        api = _StubAPI({"telemetry": {"ok": False, "error": "no psutil"}})
        sb = panels.SystemBridge(api.submit)
        self.assertTrue(sb._rows)
        self.assertIn("no psutil", sb._rows[0].get("main", ""))

    def test_flights_status_shapes(self):
        api = _StubAPI({"flights.status": {
            "ok": True, "running": True, "count": 3, "caption": "SCAN 1"}})
        fb = panels.FlightsBridge(api.submit)
        self.assertEqual(fb._toggle_label, "STOP FEED")
        self.assertTrue(fb._toggle_active)
        self.assertIn("3 AIRCRAFT", fb._status)

        api2 = _StubAPI({"flights.status": {"ok": False,
                                            "error": "OpenSky down"}})
        fb2 = panels.FlightsBridge(api2.submit)
        self.assertEqual(fb2._toggle_label, "ENABLE")
        self.assertFalse(fb2._toggle_active)
        self.assertIn("OpenSky down", fb2._status)

    def test_flights_toggle_asks_backend(self):
        api = _StubAPI({"flights.status": {"ok": True, "running": False,
                                           "count": 0}})
        fb = panels.FlightsBridge(api.submit)
        fb.toggle()
        self.assertIn(("flights.toggle", {"enabled": True}), api.submitted)

    def test_flights_evt_ingest(self):
        api = _StubAPI({"flights.status": {"ok": True, "running": True,
                                           "count": 1, "caption": ""}})
        fb = panels.FlightsBridge(api.submit)
        fb.ingest_flight_evt({"aircraft": [
            {"callsign": "NA109", "icao24": "a1", "alt_ft": 37000,
             "kts": 480, "hdg": 211}]})
        row = fb._rows[0]
        self.assertEqual(row["main"], "NA109")
        self.assertIn("FL37000", row["sub"])
        self.assertEqual(fb._status, "LIVE SWEEP · 1 AIRCRAFT SEEN")

    def test_tools_rows(self):
        api = _StubAPI({"ui.plugins": {"ok": True, "plugins": [
            {"name": "prime_video"}, {"name": "globe_manager"}]}})
        tb = panels.ToolsBridge(api.submit)
        self.assertEqual(tb._status, "2 REGISTERED")
        self.assertEqual([r["main"] for r in tb._rows],
                         ["prime_video", "globe_manager"])

    def test_unknown_panel_kind_is_rejected(self):
        # unknown kinds bail before any window/geometry work
        self.assertIsNone(panels.open_panel("nonsense", None, {},
                                            call=lambda m, p, d: d(m, {})))


# --------------------------------------------------------------------- shell
class TestIslandShell(unittest.TestCase):
    """Full shell wiring on the offscreen platform (hidden window)."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app
        cls.position_settings = _position_settings_snapshot()
        api = _StubAPI({
            "settings.getPrefs": {"ok": True, "user_name": "GURU",
                                  "assistant_name": "NEO"},
            "agents": {"ok": True, "agents": []},
            "telemetry": {"ok": True, "telemetry": {"cpu": 5, "ram_pct": 40}},
            "ui.plugins": {"ok": True, "plugins": []},
            "flights.status": {"ok": True, "running": False, "count": 0,
                               "caption": ""},
            "chat.clear": {"ok": True},
        })
        cls.api = api
        cls.shell = island.IslandShell(api, on_summon=lambda: None,
                                       on_quit=lambda: None)

    @classmethod
    def tearDownClass(cls):
        cls.shell.close()
        _restore_position_settings(cls.position_settings)

    def _pump(self, ms: float) -> None:
        end = time.perf_counter()
        while time.perf_counter() - end < ms / 1000.0:
            self.app.processEvents()
            time.sleep(0.005)

    def test_show_reaches_qml_ready(self):
        sh = self.shell
        sh.show()
        ok = False
        for _ in range(240):
            self.app.processEvents()
            time.sleep(0.005)
            if str(sh._view.status()).endswith("Ready"):
                ok = True
                break
        self.assertTrue(ok, "island QML did not reach Ready")

    def test_geometry_animation_is_reused_and_motion_can_be_disabled(self):
        sh = self.shell
        sh.show()
        animation = sh._anim
        sh.set_companion_state(island.PILL)
        self._pump(320)
        sh.set_companion_state(island.MINI)
        self._pump(320)
        self.assertIs(sh._anim, animation)
        sh.set_reduced_motion(True)
        sh.set_companion_state(island.COMPACT)
        self.assertTrue(sh.bridge.reducedMotion)
        self.assertEqual(sh._view.width(), sh._size_for_state(island.COMPACT)[0])

    def test_greeting_from_real_prefs(self):
        self._pump(200)
        self.assertEqual(self.shell.bridge.greeting, "Hello, GURU.")

    def test_handle_event_confirm_notification(self):
        sh = self.shell
        sh.handle_event("confirm.show", {"title": "Approval required",
                                         "detail": "Delete 1.2 GB?"})
        self._pump(500)
        self.assertTrue(sh.bridge.notifActive)
        self.assertEqual(sh.bridge.notifTitle, "Approval required")
        self.assertEqual(sh.bridge.notifDetail, "Delete 1.2 GB?")
        sh.handle_event("confirm.hide", {})
        self.assertFalse(sh.bridge.notifActive)

    def test_flights_evt_routes_to_panel(self):
        sh = self.shell
        sh.menu_action("flights")
        self._pump(300)
        self.assertIn("flights", sh._panels)
        # live ingest must be a no-op on the panel, never a crash
        sh.handle_event("flights", {"aircraft": [
            {"callsign": "NA109", "icao24": "a1", "alt_ft": 10000,
             "kts": 300, "hdg": 90}]})
        bridge = sh._panels["flights"].panel_bridge
        self.assertEqual(bridge._rows[0]["main"], "NA109")

    def test_menu_action_opens_panel(self):
        sh = self.shell
        sh.menu_action("agents")
        self._pump(300)
        self.assertIn("agents", sh._panels)
        sh.menu_action("agents")     # singleton: raises, doesn't duplicate
        self.assertEqual(len([k for k in sh._panels if k == "agents"]), 1)

    def test_reference_tabs_open_existing_dashboard_pages(self):
        sh = self.shell
        opened = []
        sh.on_summon = opened.append
        expected = {
            "voice": "voice", "computer": "computer", "apps": "tools",
            "files": "files", "memory": "memory", "skills": "tools",
            "settings": "settings", "activity": "home", "3d": "explain3d",
        }
        for command, page in expected.items():
            with self.subTest(command=command):
                sh.menu_action(command)
                self.assertEqual(opened[-1], page)

    def test_gesture_panel_is_available_without_opening_camera(self):
        from PySide6.QtCore import QObject, Signal

        class Adapter(QObject):
            statusChanged = Signal(str)
            active = False

            @staticmethod
            def availability():
                return True, "Gesture tracking is available."

            def stop(self):
                self.active = False

        class Controller:
            def __init__(self):
                self.gestures = Adapter()
                self.camera_indicator = type("Indicator", (), {"hide": lambda _self: None})()
                self.enabled_requests = 0

            def _enable_gestures(self):
                self.enabled_requests += 1

        controller = Controller()
        sh = self.shell
        sh.gesture_controller = controller
        sh.menu_action("gestures")
        self._pump(300)
        panel = sh._panels["gestures"]
        self.assertTrue(panel.isVisible())
        self.assertEqual(panel.panel_bridge._status, "Gesture tracking is available.")
        toggle = panel.rootObject().findChild(QObject, "gestureToggleButton")
        self.assertIsNotNone(toggle, "gesture panel should contain its camera button")
        self.assertTrue(toggle.isVisible())
        self.assertEqual(panel.panel_bridge.toggleLabel, "ENABLE CAMERA")
        self.assertFalse(controller.gestures.active)
        panel.panel_bridge.toggle()
        self.assertEqual(controller.enabled_requests, 1)
        self.assertFalse(controller.gestures.active)
        panel.close()
        sh._panels.pop("gestures", None)
        sh.gesture_controller = None

    def test_text_command_dispatches(self):
        sh = self.shell
        seen = []
        sh.on_text_command = seen.append
        sh.send_text("prime video on")
        self.assertEqual(seen, ["prime video on"])
        sh.on_text_command = None

    def test_close_shuts_everything(self):
        sh = self.shell
        sh.show()
        sh.close()
        self.assertFalse(sh.visible)
        self.assertFalse(sh._hotkey.isRunning(),
                         "the Win+J thread must be joined on close")
        # still functional afterwards (hotkey thread shut down)
        sh.handle_event("log", {"text": "still alive"})
        self.assertEqual(sh.bridge.statusText, "still alive")


class TestIslandVisibility(unittest.TestCase):
    """Win+J lifecycle: hidden at rest, summoned on demand."""

    def setUp(self):
        self.app = _app
        self.position_settings = _position_settings_snapshot()
        prefs = QSettings("JarvisNexus", "island")
        prefs.remove("positionMode")
        prefs.remove("screenName")
        prefs.setValue("pos", "137,249")
        prefs.setValue("corner", "bottom-left")
        prefs.sync()
        self.seen = []
        api = _StubAPI({"settings.getPrefs": {"ok": True, "user_name": "GURU"},
                        "flights.status": {"ok": True, "running": False,
                                           "count": 0, "caption": ""}})
        self.shell = island.IslandShell(api, on_visibility=self.seen.append)

    def tearDown(self):
        self.shell.close()
        _restore_position_settings(self.position_settings)

    def _pump(self, ms: float) -> None:
        end = time.perf_counter()
        while time.perf_counter() - end < ms / 1000.0:
            self.app.processEvents()
            time.sleep(0.005)

    def test_starts_hidden(self):
        self.assertFalse(self.shell.visible)

    def test_reference_companion_starts_as_a_pill_and_escape_keeps_it_available(self):
        sh = self.shell
        self.assertEqual(sh.bridge.companionState, island.PILL)
        self.assertEqual((sh._view.width(), sh._view.height()),
                         sh._size_for_state(island.PILL))
        sh.collapse()
        self.assertEqual(sh.bridge.companionState, island.PILL)

    def test_legacy_position_defaults_to_primary_top_centre(self):
        sh = self.shell
        screen = QGuiApplication.primaryScreen()
        self.assertIsNotNone(screen)
        expected = sh._geometry_for_state(island.PILL)
        self.assertEqual(sh._position_mode, "top-centre")
        self.assertEqual(sh._screen_name, screen.name())
        self.assertEqual(sh._view.geometry(), expected)

    def test_winj_cycle(self):
        sh = self.shell
        sh._on_winj()                        # hidden -> summoned (compact)
        self._pump(120)
        self.assertTrue(sh.visible)
        sh._on_winj()                        # compact -> hidden
        self._pump(80)
        self.assertFalse(sh.visible)
        sh._on_winj()                        # summoned again
        self._pump(120)
        self.assertTrue(sh.visible)
        sh.expand()                          # click: expand to the assistant
        for _ in range(300):
            self._pump(10)
            if sh.bridge.expanded:
                break
        self.assertTrue(sh.bridge.expanded)
        self.assertTrue(sh.visible)
        sh._on_winj()                        # expanded -> hidden
        self._pump(80)
        self.assertFalse(sh.visible)

    def test_winj_opens_compact_assistant_state(self):
        sh = self.shell
        sh._on_winj()
        for _ in range(80):
            self._pump(10)
            if sh.bridge.companionState == island.COMPACT:
                break
        self.assertTrue(sh.visible)
        self.assertEqual(sh.bridge.companionState, island.COMPACT)
        self.assertEqual((sh._view.width(), sh._view.height()),
                         (island.COMPACT_W, island.COMPACT_H))
        sh._on_winj()
        self._pump(80)
        self.assertFalse(sh.visible)

    def test_mini_pill_and_expanded_states_stay_top_centered_and_bounded(self):
        sh = self.shell
        screen = QGuiApplication.primaryScreen()
        self.assertIsNotNone(screen)
        sh._position_mode = "top-centre"
        sh._screen_name = screen.name()
        sh.set_reduced_motion(True)
        available = screen.availableGeometry()

        for state in (island.MINI, island.PILL, island.COMPACT):
            with self.subTest(state=state):
                target = sh._geometry_for_state(state)
                self.assertEqual(
                    target.x(),
                    available.x() + (available.width() - target.width()) // 2)
                self.assertEqual(target.y(), available.y() + island.TOP_GAP)
                self.assertGreaterEqual(target.x(), available.x())
                self.assertLessEqual(target.right(), available.right())
                self.assertLessEqual(target.bottom(), available.bottom())
                sh._morph_state(state)
                self.assertEqual(sh._view.geometry(), target)

    def test_hover_reveals_pill_then_returns_to_mini(self):
        sh = self.shell
        sh.set_reduced_motion(True)
        sh.show()
        sh.set_companion_state(island.MINI)
        sh.hover_compact(True)
        self.assertEqual(sh.bridge.companionState, island.PILL)
        sh.hover_compact(False)
        self._pump(360)
        self.assertEqual(sh.bridge.companionState, island.MINI)

    def test_compact_quick_actions_route_to_shell_settings(self):
        sh = self.shell
        old_top = sh.always_on_top
        try:
            sh.bridge.append_chat("you", "temporary")
            sh.menu_action("clear")
            self.assertEqual(sh.bridge.chatMessages, [])
            self.assertIn(("chat.clear", {}), sh.api.submitted)

            sh._position_mode = "custom"
            sh._custom_position = (50, 60)
            sh.set_reduced_motion(True)
            sh.menu_action("reset-position")
            self.assertEqual(sh._position_mode, "top-centre")
            self.assertIsNone(sh._custom_position)
            self.assertEqual(
                sh._screen_name, QGuiApplication.primaryScreen().name())
            sh.menu_action("top")
            self.assertEqual(sh.always_on_top, not old_top)
        finally:
            sh._always_on_top = old_top
            sh._prefs.setValue("alwaysOnTop", old_top)
            sh.bridge.set_always_on_top(old_top)

    def test_drag_persists_monitor_and_reset_restores_top_centre(self):
        sh = self.shell
        sh.set_reduced_motion(True)
        sh.drag_press(10, 10)
        sh.drag_move(30, 30)
        sh.drag_release(30, 30)

        self.assertEqual(sh._position_mode, "custom")
        self.assertEqual(sh._custom_position,
                         (sh._view.x(), sh._view.y()))
        screen = sh._screen_for_rect(sh._view.geometry())
        self.assertEqual(sh._screen_name, screen.name())
        if screen.name():
            self.assertEqual(sh._prefs.value("screenName"), screen.name())
        else:
            # Headless/offscreen Qt exposes its primary monitor with an empty
            # name, which QSettings treats as removal of the key.
            self.assertIn(sh._prefs.value("screenName"), (None, ""))

        sh.menu_action("reset-position")
        self.assertEqual(sh._position_mode, "top-centre")
        self.assertIsNone(sh._custom_position)
        self.assertEqual(sh._view.geometry(),
                         sh._geometry_for_state(sh._target_state))

    def test_approval_shows_the_hidden_pill(self):
        sh = self.shell
        if sh.visible:
            sh.hide()
        self.assertFalse(sh.visible)
        sh.handle_event("confirm.show", {"title": "Approval",
                                         "detail": "Delete 1.2 GB?"})
        self._pump(120)
        self.assertTrue(sh.visible)
        self.assertTrue(sh.bridge.notifActive)
        sh.handle_event("confirm.hide", {})

    def test_visibility_callback_fired(self):
        sh = self.shell
        sh.show()
        self._pump(100)
        self.assertTrue(sh.bridge.islandVisible)
        self.assertIsNotNone(sh.bridge._gaze_timer)
        sh.hide()
        self._pump(50)
        self.assertFalse(sh.bridge.islandVisible)
        self.assertIsNone(sh.bridge._gaze_timer)
        self.assertEqual(self.seen[-2:], [True, False])


if __name__ == "__main__":
    unittest.main()
