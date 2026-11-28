# The autonomous loop: observe -> think -> decide -> act -> correct -> reflect -> learn.
from __future__ import annotations
import logging
import threading
import time
from core.mind import journal
from core.mind.beliefs import beliefs
from core.mind.arbiter import Arbiter
from core.mind.executor import Executor
from core.mind.listener import listener
from core.mind.planner import planner
from core.mind.policy import Trust
from core.mind.reflector import reflector
from core.mind.self_correct import SelfCorrector
from core.mind.self_initiate import InitiationCandidate, initiator
from core.mind.self_learn import skill_library
from core.mind.self_model import self_model
from core.mind.self_preserve import preserver
from core.mind.self_reflect import self_reflector
log = logging.getLogger(__name__)
class AutonomousMind:
    # Observe, think, decide, act, correct, reflect, learn.
    def __init__(self, tick_sec: float = 60.0, plugin_registry=None, ui=None) -> None:
        self.tick_sec = tick_sec
        self.executor = Executor(plugin_registry, ui)
        self.corrector = SelfCorrector(self.executor)
        self.arbiter = Arbiter()
        self._stop = threading.Event()
        self._thread = None
        self._notify = None
        self._busy = threading.Lock()
        # Timestamp of the last read-only self-scan (see _maybe_self_scan).
        self._last_self_scan = 0.0
        # True while a self-scan worker is in flight, so a slow scan cannot
        # stack up a second one and the tick thread is never blocked by it.
        self._self_scan_running = False
        listener.on_signal(self._on_external_signal)

    # ---------- lifecycle ----------
    def set_notifier(self, cb) -> None:
        self._notify = cb
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        listener.start()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="jarvis-mind", daemon=True)
        self._thread.start()
        journal.record("observe", "Mind online - observing the world.")

    def stop(self) -> None:
        self._stop.set()
        listener.stop()
        if self._thread:
            self._thread.join(timeout=5)
        journal.record("observe", "Mind offline.")

    # ---------- helpers ----------
    def _say(self, text: str, cooldown_key: str = "", priority: int = 5) -> None:
        if not text:
            return
        candidate = InitiationCandidate(text, priority, "mind", cooldown_key)
        if initiator.consider(candidate) and self._notify:
            try:
                self._notify(text)
            except Exception:
                log.exception("Notifier failed")

    def _on_external_signal(self, sig) -> None:
        self_model.record_observation()
        if sig.priority >= 6:
            journal.record("observe", f"[{sig.source}] {sig.content}", priority=sig.priority)

    def note_user_speech(self) -> None:
        """Called from the receive loop whenever the user speaks.

        The mind ticks on a fixed timer and has no other way to know the user is
        mid-conversation; without this its unprompted suggestions land on top of
        the user's own question. Forwarded straight to the initiator, which owns
        the grace window.
        """
        try:
            initiator.note_user_speech()
        except Exception:
            log.exception("note_user_speech failed")

    # ---------- the tick ----------
    def tick_once(self) -> None:
        if not self._busy.acquire(blocking=False):
            return
        try:
            self._tick()
        finally:
            self._busy.release()

    def _tick(self) -> None:
        state = beliefs.snapshot()
        self_model.record_observation()
        journal.record("observe",
                       f"hour={state.hour_of_day} tasks={state.tasks_open} "
                       f"blocked={state.tasks_blocked} app={state.current_app or 'unknown'}",
                       snapshot=state.__dict__)

        # 1. Think
        self_model.record_thought()
        candidate = planner.think()

        # 2. Decide
        verdict = self.arbiter.judge(candidate)
        journal.record("decide", verdict.reason,
                       allowed=verdict.allowed, mode=verdict.mode.value)

        # 3. A question only the user can answer
        if verdict.allowed and candidate.ask_user:
            self._say(candidate.ask_user, priority=6)
            self._review_if_due()
            return
        if not verdict.allowed or not candidate.action:
            self._review_if_due()
            return
        explanation = candidate.action.get("explanation") or candidate.reasoning
        # 4a. SUGGEST - notify only, never execute
        if verdict.mode == Trust.SUGGEST:
            self._say(f"Sir, I would like to {explanation}. Say the word and I will do it.",
                      cooldown_key=candidate.action.get("tool", ""), priority=6)
            self._review_if_due()
            return
        if verdict.mode == Trust.NEVER:
            self._review_if_due()
            return
        # 5. ACT (AUTO / SILENT) with self-correction
        ok, why = preserver.can_act()
        if not ok:
            journal.record("decide", f"Action suppressed: {why}")
            self._review_if_due()
            return
        preserver.record_action()

        result = self.executor.run(candidate.action)
        if not result.success:
            recovered = self.corrector.recover(candidate.action, result.error)
            if recovered:
                result.success = True
                result.output = recovered
                journal.record("reflect", "Self-corrected a failed action.")

        # 6. Reflect + learn
        if result.success:
            reflector.reflect(candidate.action, result, candidate.goal_id)
            skill_library.record_success(
                f"auto:{candidate.action.get('tool')}",
                [candidate.action],
                str(candidate.action.get("explanation") or candidate.reasoning),
            )

        # 7. Report only when the user would want to know
        if verdict.mode == Trust.AUTO:
            status = "Done" if result.success else "Failed"
            self._say(f"{status}: {explanation}",
                      cooldown_key=candidate.action.get("tool", ""), priority=4)

        # 8. Occasional self-review
        self._review_if_due()

    def _review_if_due(self) -> None:
        # Consolidation runs in the nightly window only, and its own guard makes
        # it idempotent, so a restart at 3:05 cannot compress the same day twice.
        try:
            from core.mind import consolidation
            if consolidation.due_for_run():
                report = consolidation.consolidate()
                journal.record("reflect",
                               f"Consolidated journal: {report.get('summarised', 0)} day(s), "
                               f"{report.get('promoted', 0)} new long-term theme(s).")
        except Exception:
            log.exception("Consolidation failed")
        if self_reflector.due():
            try:
                self_reflector.review_last_hour()
            except Exception:
                log.exception("Self review failed")
        self._maybe_self_scan()

    # How often the mind inspects its own source. Deliberately slow: this is a
    # background courtesy, not a hot path, and the scan reads every .py file.
    _SELF_SCAN_INTERVAL = 24 * 3600
    def _maybe_self_scan(self) -> None:
        # Run a read-only self-check at most once a day and report findings.
        # This NEVER fixes anything: it can only observe and, if something
        # critical is found, mention it. Applying a fix is a separate,
        # confirmation-gated action the user drives - see core/selfcheck/applier.py
        # and core/permissions.ALWAYS_CONFIRM. Keeping detection and repair apart
        # is the entire reason an autonomous loop can be allowed near its own
        # source at all. (A plain comment, not a docstring: triple quotes written
        # between single ones have been mangled on save more than once here.)
        now = time.time()
        if now - self._last_self_scan < self._SELF_SCAN_INTERVAL:
            return
        # Do not start a scan while one is still running, and do not let a slow
        # one hold up the tick that follows. The scan is a background courtesy;
        # the mind's own loop matters more, so it runs on a worker thread and
        # this method always returns promptly.
        if getattr(self, "_self_scan_running", False):
            return
        self._last_self_scan = now
        self._self_scan_running = True
        threading.Thread(target=self._self_scan_worker, daemon=True,
                         name="mind-self-scan").start()

    def _self_scan_worker(self) -> None:
        # Runs the scan off the tick thread. Every failure path ends here, and
        # none of them can reach the tick loop.
        #
        # This was previously inline, and a single bad module hung it forever:
        # detect()'s import pass executed scripts/test_sandbox_limits.py, which
        # runs `while True: pass` at module level. A hang is not an Exception,
        # so the surrounding try/except caught nothing, no message was spoken
        # and the tick thread never came back. The mind silently stopped.
        try:
            from core.selfcheck.detector import detect
            from core.selfcheck.diagnosis import diagnose
            rep = detect()
            plans = diagnose(rep)
            critical = [p for p in plans if p.finding.severity == "critical"]
            journal.record(
                "observe",
                f"self-scan: {rep.files_scanned} files, "
                f"{len(rep.findings)} findings, {len(critical)} critical",
            )
            if critical:
                first = critical[0].finding
                # priority=5, not 3. SelfInitiator.consider() drops anything
                # below 4 outright (`if cand.priority < 4: return False`), so the
                # old value of 3 meant this notification could NEVER be spoken --
                # not at night, not by day. It now clears the floor, and stays
                # above the quiet-hours requirement (priority < 8 is held back
                # between 23:00 and 07:00), which is the right behaviour for a
                # code-health notice: it waits for morning rather than waking you.
                self._say(
                    f"Self-check found {len(critical)} critical issue(s) in my code, "
                    f"starting with {first.path}:{first.line}. "
                    f"Ask me to check myself to review.",
                    cooldown_key="self_scan", priority=5,
                )
        except Exception:
            log.exception("Self-scan failed")
        finally:
            # Always clear the guard, or one failure disables scanning for the
            # rest of the process lifetime.
            self._self_scan_running = False

    def _loop(self) -> None:
        try:
            self.tick_once()
        except Exception:
            log.exception("Initial mind tick failed")
        while not self._stop.wait(self.tick_sec):
            try:
                self.tick_once()
            except Exception:
                log.exception("Mind tick failed")
                journal.record("observe", "Tick crashed (logged)")
