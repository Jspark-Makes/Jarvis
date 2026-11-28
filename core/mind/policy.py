from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
class Trust(str, Enum):
    NEVER='never'; SUGGEST='suggest'; AUTO='auto'; SILENT='silent'
@dataclass
class AutonomyPolicy:
    trust: dict[str, Trust] = field(default_factory=lambda: {
        'read_memory':Trust.SILENT,'read_calendar':Trust.SILENT,'read_system_stats':Trust.SILENT,
        'write_memory':Trust.AUTO,'write_journal':Trust.SILENT,'create_goal':Trust.AUTO,
        'update_task_status':Trust.SUGGEST,'create_reminder':Trust.AUTO,'create_routine':Trust.SUGGEST,
        'send_message':Trust.NEVER,'write_files':Trust.SUGGEST,
        'wallpaper':Trust.SUGGEST,
        'compute':Trust.AUTO,
        'launch_game':Trust.SUGGEST,
        'calls_auto_reply':Trust.NEVER,
        'delete_files':Trust.NEVER,'run_shell':Trust.NEVER,'launch_app':Trust.SUGGEST,
        # Self-repair: the mind may inspect and stage, but never writes its own
        # source. The IRREVERSIBLE step (selfcheck_apply) is Trust.NEVER here in
        # addition to being confirm-gated in core/permissions.ALWAYS_CONFIRM -
        # two independent locks on the one action that could corrupt the code.
        'selfcheck':Trust.SUGGEST,
        'selfcheck_scan':Trust.SILENT,'selfcheck_list':Trust.SILENT,
        'selfcheck_preview':Trust.SILENT,'selfcheck_stage':Trust.SUGGEST,
        'selfcheck_apply':Trust.NEVER,'selfcheck_rollback':Trust.NEVER,
    })
    max_actions_per_hour: int = 20
    max_llm_calls_per_hour: int = 60
    quiet_hours: tuple[int,int] = (23,7)
    allow_proactive_speech: bool = True
    def level(self, category: str) -> Trust: return self.trust.get(category, Trust.SUGGEST)
    def in_quiet_hours(self, hour: int) -> bool:
        start,end=self.quiet_hours
        return start <= hour < end if start < end else hour >= start or hour < end
policy = AutonomyPolicy()
