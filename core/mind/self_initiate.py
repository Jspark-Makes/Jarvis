# PILLAR 7 - decide when JARVIS may speak up unprompted.
from __future__ import annotations
import time
from dataclasses import dataclass, field
from datetime import datetime
from core.mind import journal
from core.mind.policy import policy

@dataclass
class InitiationCandidate:
    text: str
    priority: int
    reason: str
    cooldown_key: str = ""
    ts: float = field(default_factory=time.time)

class SelfInitiator:
    # How long after the user last spoke that unprompted speech is held back.
    # The mind's tick is a fixed 60 s timer and knows nothing about the
    # conversation, so without this a wallpaper suggestion can land in the
    # middle of a question about an LED. The ProactiveEngine already gates on
    # `_last_user_speech`; this gives the mind's `_say` path the same rule.
    USER_SPEECH_GRACE_SEC = 45.0

    def __init__(self, max_per_hour: int = 6, min_gap_sec: int = 120) -> None:
        self.max_per_hour = max_per_hour
        self.min_gap_sec = min_gap_sec
        self._history: list[float] = []
        self._cooldowns: dict[str, float] = {}
        self._last_spoke = 0.0
        # Monotonic timestamp of the user's last utterance. 0.0 means "never
        # heard from", which must NOT suppress a greeting on a fresh start.
        self._user_spoke_at = 0.0

    def note_user_speech(self) -> None:
        """Record that the user just spoke. Called from the receive loop on
        every input transcript, exactly where `_last_user_speech` is set."""
        self._user_spoke_at = time.monotonic()

    def user_speaking_recently(self) -> bool:
        if not self._user_spoke_at:
            return False
        return (time.monotonic() - self._user_spoke_at) < self.USER_SPEECH_GRACE_SEC

    def consider(self, cand: InitiationCandidate) -> bool:
        if not policy.allow_proactive_speech:
            journal.record("decide", "Initiation suppressed: proactive speech disabled")
            return False
        # Do not talk over the user. A high-priority notice (>= 7) still gets
        # through — a hardware alert matters enough to interrupt; a wallpaper
        # idea does not.
        if cand.priority < 7 and self.user_speaking_recently():
            journal.record("decide", "Initiation suppressed: user spoke recently")
            return False
        now = time.time()
        if cand.cooldown_key:
            if now - self._cooldowns.get(cand.cooldown_key, 0.0) < self.min_gap_sec:
                journal.record("decide", f"Initiation suppressed: cooldown on {cand.cooldown_key}")
                return False
        if now - self._last_spoke < 45:
            return False
        recent = [t for t in self._history if t > now - 3600]
        if len(recent) >= self.max_per_hour:
            journal.record("decide", "Initiation suppressed: hourly cap reached")
            return False
        if cand.priority < 4:
            return False
        if policy.in_quiet_hours(datetime.now().hour) and cand.priority < 8:
            journal.record("decide", "Initiation suppressed: quiet hours")
            return False
        self._history.append(now)
        self._last_spoke = now
        if cand.cooldown_key:
            self._cooldowns[cand.cooldown_key] = now
        journal.record("decide", f"Speaking up: {cand.reason}", priority=cand.priority)
        return True

initiator = SelfInitiator()
