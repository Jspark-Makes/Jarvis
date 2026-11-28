from __future__ import annotations
import json, threading, time, uuid
from dataclasses import dataclass, asdict, field
from pathlib import Path
from core.paths import data_path

GOALS_PATH=data_path('data','mind','goals.json')
_lock=threading.RLock()
@dataclass
class Goal:
    id:str; title:str; why:str; status:str='active'; source:str='jarvis'; priority:int=5; created_at:float=0; updated_at:float=0; due_at:float|None=None; progress_notes:list[str]=field(default_factory=list); related_task_ids:list[str]=field(default_factory=list)
def _load():
    try: return json.loads(GOALS_PATH.read_text(encoding='utf-8')) if GOALS_PATH.exists() else {}
    except Exception: return {}
def _save(data):
    tmp=GOALS_PATH.with_suffix('.tmp'); tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf-8'); tmp.replace(GOALS_PATH)
def create(title,why,priority=5,source='jarvis',due_at=None):
    now=time.time(); g=Goal(uuid.uuid4().hex[:8],title,why,priority=priority,source=source,created_at=now,updated_at=now,due_at=due_at)
    with _lock: data=_load(); data[g.id]=asdict(g); _save(data)
    return g
def update(goal_id,**fields):
    with _lock:
        data=_load()
        if goal_id not in data:return None
        data[goal_id].update(fields); data[goal_id]['updated_at']=time.time(); _save(data); return Goal(**data[goal_id])
def add_note(goal_id,note):
    with _lock:
        data=_load()
        if goal_id in data: data[goal_id].setdefault('progress_notes',[]).append(note); data[goal_id]['updated_at']=time.time(); _save(data)
def all_goals(): return [Goal(**g) for g in _load().values()]
def active(): return sorted([g for g in all_goals() if g.status=='active'],key=lambda g:(g.priority,-g.created_at))
