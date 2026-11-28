from __future__ import annotations
import json, threading, time, uuid
from dataclasses import dataclass, asdict, field
from pathlib import Path
from core.paths import data_path

JOURNAL_PATH=data_path('data','mind','journal.jsonl')
_lock=threading.RLock()
@dataclass
class Thought:
    id:str; ts:float; kind:str; content:str; meta:dict=field(default_factory=dict)
def record(kind:str, content:str, **meta)->Thought:
    item=Thought(uuid.uuid4().hex[:8],time.time(),kind,str(content),meta)
    with _lock: JOURNAL_PATH.open('a',encoding='utf-8').write(json.dumps(asdict(item),ensure_ascii=False)+'\n')
    return item
def tail(n:int=50)->list[Thought]:
    if not JOURNAL_PATH.exists(): return []
    out=[]
    try: lines=JOURNAL_PATH.read_text(encoding='utf-8').splitlines()[-n:]
    except OSError: return []
    for line in lines:
        try: out.append(Thought(**json.loads(line)))
        except Exception: pass
    return out
