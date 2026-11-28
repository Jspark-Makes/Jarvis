# PILLAR 10 - answer why did you do that from the journal.
from __future__ import annotations
from core.mind import journal
from core.mind import prompt as mind_prompt

SYSTEM = (
    "You explain JARVIS's own past decisions in plain English. Given a journal "
    "excerpt and a question, explain what happened and why. Be direct, reference "
    "specific entries, and keep it under four sentences. Never invent entries."
)

class SelfExplainer:
    def explain(self, question: str, window: int = 40) -> str:
        entries = journal.tail(window)
        if not entries:
            return "My journal is empty, so there is nothing to reconstruct yet."
        log_text = "\n".join(f"[{t.ts:.0f}] [{t.kind}] {t.content}" for t in entries)
        answer = mind_prompt.ask(SYSTEM, f"## JOURNAL\n{log_text}\n\n## QUESTION\n{question}", timeout=60)
        if answer:
            return answer
        # No local model: answer deterministically from the journal itself.
        recent = entries[-6:]
        summary = "; ".join(f"{t.kind}: {t.content}" for t in recent)
        return f"Here is my recent journal without commentary: {summary}"

    def explain_last_action(self) -> str:
        return self.explain("What was the last thing I did, and why?")

explainer = SelfExplainer()
