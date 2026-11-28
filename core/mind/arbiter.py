from __future__ import annotations
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from core.mind import journal
from core.mind.policy import Trust, policy
from core.mind.safety import is_forbidden
@dataclass
class Verdict: allowed:bool; mode:Trust; reason:str
class Arbiter:
    def __init__(self): self._times=deque(maxlen=200)
    def judge(self,candidate):
        forbidden,why=is_forbidden(candidate.action or {})
        if forbidden: journal.record('decide',f'Blocked by safety: {why}'); return Verdict(False,Trust.NEVER,why)
        if candidate.action is None and not candidate.ask_user:return Verdict(False,Trust.NEVER,'no action planned')
        if candidate.action and candidate.urgency<4:return Verdict(False,Trust.NEVER,'urgency below threshold')
        now=time.time(); self._times=deque([x for x in self._times if x>now-3600],maxlen=200)
        if len(self._times)>=policy.max_actions_per_hour:return Verdict(False,Trust.NEVER,'action rate limit reached')
        if candidate.ask_user:return Verdict(True,Trust.SUGGEST,'asking user')
        category=candidate.action.get('category',''); level=policy.level(category)
        if policy.in_quiet_hours(datetime.now().hour) and level != Trust.SILENT:return Verdict(False,Trust.NEVER,'quiet hours')
        if level in (Trust.NEVER,Trust.SUGGEST): return Verdict(level==Trust.SUGGEST,level,f'{category} requires approval' if level==Trust.NEVER else 'suggesting to user')
        self._times.append(now); return Verdict(True,level,'allowed')
