from __future__ import annotations
import threading, time
from dataclasses import dataclass, field
from datetime import datetime
from core.data.bus import bus
@dataclass
class WorldState:
    tasks_open:int=0; tasks_blocked:int=0; current_app:str=''; current_window:str=''; next_event_title:str=''; next_event_in_min:float=9999; cpu_percent:float=0; ram_percent:float=0; hour_of_day:int=0; is_weekend:bool=False; updated_at:float=0; extra:dict=field(default_factory=dict)
class Beliefs:
    def __init__(self): self._state=WorldState(); self._lock=threading.RLock(); bus.subscribe('workspace.snapshot',self._workspace); bus.subscribe('activity.current',self._activity); bus.subscribe('system.stats',self._system)
    def _workspace(self,data):
        with self._lock:
            tasks=data.get('tasks',[]); self._state.tasks_open=sum(1 for t in tasks if str(t.get('status','')).upper() not in ('DONE','COMPLETED')); self._state.tasks_blocked=sum(1 for t in tasks if str(t.get('status','')).upper()=='BLOCKED'); self._state.updated_at=time.time()
    def _activity(self,data):
        with self._lock: self._state.current_app=str(data.get('current_app','')); self._state.current_window=str(data.get('current_title',''))
    def _system(self,data):
        with self._lock: self._state.cpu_percent=float(data.get('cpu',data.get('cpu_percent',0)) or 0); self._state.ram_percent=float(data.get('ram',data.get('ram_percent',0)) or 0)
    def snapshot(self):
        with self._lock: self._state.hour_of_day=datetime.now().hour; self._state.is_weekend=datetime.now().weekday()>=5; return WorldState(**self._state.__dict__)
    def to_prompt(self):
        s=self.snapshot(); return f'Time: {s.hour_of_day}:00 ({"weekend" if s.is_weekend else "weekday"})\nTasks: {s.tasks_open} open, {s.tasks_blocked} blocked\nCurrently: {s.current_app} — {s.current_window}\nCPU {s.cpu_percent:.0f}% · RAM {s.ram_percent:.0f}%'
beliefs=Beliefs()
