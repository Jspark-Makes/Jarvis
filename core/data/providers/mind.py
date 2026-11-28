from core.data.providers.base import BaseProvider
from core.mind import goals, journal
from core.mind.beliefs import beliefs
from core.mind.self_model import self_model
from core.mind.self_learn import skill_library
from core.mind.self_preserve import preserver
class MindProvider(BaseProvider):
    topic = 'mind.snapshot'
    interval_sec = 3.0
    def fetch(self):
        return {
            'goals': [
                {'id': g.id, 'title': g.title, 'why': g.why, 'priority': g.priority,
                 'source': g.source, 'status': g.status, 'notes': g.progress_notes[-3:]}
                for g in goals.active()
            ],
            'world': beliefs.to_prompt(),
            'self': self_model.to_dict(),
            'skills': skill_library.to_dict()[:6],
            'budget': preserver.to_dict(),
            'journal': [
                {'ts': t.ts, 'kind': t.kind, 'content': t.content, 'meta': t.meta}
                for t in journal.tail(50)
            ],
        }
