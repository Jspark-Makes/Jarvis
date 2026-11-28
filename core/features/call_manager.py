# Auto-reply to incoming calls, with per-contact bulk rules.

#Backends, in preference order:
#  1. ADB (Android over USB)   - can read call state, send SMS, hang up
#  2. File bridge (Tasker/MacroDroid) - any phone, phone writes a JSON file
#  3. Off (Windows Phone Link cannot send SMS or hang up reliably)

#The manager only ever *reacts* to a call the phone already reports. It never
#places calls. JARVIS only reacts to a call the phone already reports; it has no
#outbound calling capability at all.

from __future__ import annotations
import json
import logging
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Callable

from core.features import rules_store

log = logging.getLogger(__name__)

from core.paths import USER_DATA_DIR

BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = USER_DATA_DIR / "data"
CALL_LOG = DATA_DIR / "calls.jsonl"
BRIDGE_IN = DATA_DIR / "incoming_call.json"
BRIDGE_OUT = DATA_DIR / "sms_outbox.json"
BRIDGE_HANGUP = DATA_DIR / "hangup.cmd"


class ReplyMode(str, Enum):
    OFF = "off"
    ALWAYS = "always"
    WHITELIST = "whitelist"
    BLACKLIST = "blacklist"
    SCHEDULED = "scheduled"


@dataclass
class ContactRule:
    match: str            # name fragment or number fragment, lower-cased
    message: str


@dataclass
class CallRule:
    mode: str = ReplyMode.OFF.value
    message: str = "I'll call you back later."
    whitelist: list = field(default_factory=list)
    blacklist: list = field(default_factory=list)
    contact_rules: list = field(default_factory=list)   # [{"match","message"}]
    schedule_start_hour: int = 9
    schedule_end_hour: int = 22
    log_calls: bool = True
    hang_up: bool = True


@dataclass
class IncomingCall:
    number: str
    contact: str
    ts: float


@dataclass
class CallEvent:
    number: str
    contact: str
    action: str
    message: str
    ts: float


# ── backends ────────────────────────────────

class CallBackend:
    name = "none"
    def available(self) -> bool:
        return False
    def get_active_call(self):
        return None
    def send_sms(self, number: str, message: str) -> bool:
        return False
    def hang_up(self) -> bool:
        return False


class ADBBackend(CallBackend):
    name = "adb"

    def __init__(self) -> None:
        self._adb = shutil.which("adb")

    def available(self) -> bool:
        if not self._adb:
            return False
        try:
            out = subprocess.check_output([self._adb, "devices"], text=True, timeout=4)
            return any("\tdevice" in line for line in out.splitlines())
        except Exception:
            return False

    def get_active_call(self):
        if not self._adb:
            return None
        try:
            out = subprocess.check_output(
                [self._adb, "shell", "dumpsys", "telephony.registry"],
                text=True, timeout=4,
            )
        except Exception:
            return None
        state = ""
        number = ""
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("mCallState="):
                state = line.split("=", 1)[1].strip()
            elif line.startswith("mCallIncomingNumber="):
                number = line.split("=", 1)[1].strip()
        if state == "1" and number:
            return IncomingCall(number=number, contact="", ts=time.time())
        return None

    def send_sms(self, number: str, message: str) -> bool:
        if not self._adb or not number:
            return False
        try:
            subprocess.check_call([
                self._adb, "shell", "am", "start", "-a",
                "android.intent.action.SENDTO", "-d", f"sms:{number}",
                "--es", "sms_body", message, "--ez", "exit_on_sent", "true",
            ], timeout=6)
            time.sleep(1.5)
            subprocess.check_call([self._adb, "shell", "input", "keyevent", "66"], timeout=4)
            return True
        except Exception:
            log.exception("ADB SMS failed")
            return False

    def hang_up(self) -> bool:
        if not self._adb:
            return False
        try:
            subprocess.check_call(
                [self._adb, "shell", "input", "keyevent", "KEYCODE_ENDCALL"], timeout=4)
            return True
        except Exception:
            return False


class FileBackend(CallBackend):
    "Tasker / MacroDroid bridge: phone writes a small JSON file."
    name = "file-bridge"

    def available(self) -> bool:
        # Always usable; the guide tells the user how to drive it.
        return True

    def get_active_call(self):
        if not BRIDGE_IN.exists():
            return None
        try:
            data = json.loads(BRIDGE_IN.read_text(encoding="utf-8"))
        except Exception:
            return None
        if str(data.get("state", "")).lower() != "ringing":
            return None
        stamp = float(data.get("ts") or 0) or BRIDGE_IN.stat().st_mtime
        # Ignore stale files so a forgotten bridge does not replay forever.
        if time.time() - stamp > 90:
            return None
        return IncomingCall(number=str(data.get("number", "")),
                            contact=str(data.get("contact", "")), ts=stamp)

    def send_sms(self, number: str, message: str) -> bool:
        try:
            BRIDGE_OUT.write_text(json.dumps(
                {"to": number, "text": message, "ts": time.time()}), encoding="utf-8")
            return True
        except Exception:
            return False

    def hang_up(self) -> bool:
        try:
            BRIDGE_HANGUP.write_text("hangup", encoding="utf-8")
            return True
        except Exception:
            return False


class CallManager:
    def __init__(self, notifier: Callable[[str], None] | None = None) -> None:
        self.rule = CallRule()
        self._backend: CallBackend | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_ts = 0.0
        self._on_notify = notifier
        self._load()

    # ── persistence ──
    def _load(self) -> None:
        data = rules_store.section("call")
        if not data:
            return
        known = {f for f in CallRule().__dataclass_fields__}
        try:
            self.rule = CallRule(**{k: v for k, v in data.items() if k in known})
        except Exception:
            log.exception("Could not load call rule")

    def _save(self) -> None:
        rules_store.save_section("call", asdict(self.rule))

    # ── public API ──
    def set_auto_reply(self, message: str, mode: str = ReplyMode.ALWAYS.value) -> str:
        message = (message or "").strip()
        if not message:
            return "I need a message to send to callers."
        self.rule.message = message
        self.rule.mode = mode if mode in {m.value for m in ReplyMode} else ReplyMode.ALWAYS.value
        self._save()
        return f"Auto-reply on. Every caller will get: '{message}'"

    def stop_auto_reply(self) -> str:
        self.rule.mode = ReplyMode.OFF.value
        self._save()
        return "Auto-reply off. Calls will ring normally."

    def set_message(self, message: str) -> str:
        message = (message or "").strip()
        if not message:
            return "What should the message be?"
        self.rule.message = message
        self._save()
        return f"Message updated: '{message}'"

    def set_schedule(self, start_hour: int, end_hour: int) -> str:
        self.rule.schedule_start_hour = int(start_hour)
        self.rule.schedule_end_hour = int(end_hour)
        self.rule.mode = ReplyMode.SCHEDULED.value
        self._save()
        return f"Auto-replying only between {start_hour}:00 and {end_hour}:00."

    def add_whitelist(self, value: str) -> str:
        value = (value or "").strip()
        if not value:
            return "Which number or name?"
        if value not in self.rule.whitelist:
            self.rule.whitelist.append(value)
        self.rule.mode = ReplyMode.WHITELIST.value
        self._save()
        return f"Only replying to {value} now."

    def add_blacklist(self, value: str) -> str:
        value = (value or "").strip()
        if not value:
            return "Which number or name?"
        if value not in self.rule.blacklist:
            self.rule.blacklist.append(value)
        self.rule.mode = ReplyMode.BLACKLIST.value
        self._save()
        return f"Replying to everyone except {value} now."

    def add_contact_rule(self, match: str, message: str) -> str:
        match = (match or "").strip()
        message = (message or "").strip()
        if not match or not message:
            return "I need both a contact and a message."
        rules = [r for r in self.rule.contact_rules if r.get("match", "").lower() != match.lower()]
        rules.append({"match": match, "message": message})
        self.rule.contact_rules = rules
        self.rule.mode = ReplyMode.ALWAYS.value
        self._save()
        return f"When {match} calls I will say: '{message}'"

    def clear_contact_rules(self) -> str:
        self.rule.contact_rules = []
        self._save()
        return "Per-contact call rules cleared."

    def status(self) -> str:
        if self.rule.mode == ReplyMode.OFF.value:
            extra = f" {len(self.rule.contact_rules)} per-contact rule(s) stored." if self.rule.contact_rules else ""
            return "Auto-reply is off." + extra
        lines = [f"Auto-reply is {self.rule.mode}. Default message: '{self.rule.message}'"]
        for r in self.rule.contact_rules[:5]:
            lines.append(f"  - {r.get('match')}: '{r.get('message')}'")
        return "\n".join(lines)

    def recent_events(self, limit: int = 20) -> list[dict]:
        if not CALL_LOG.exists():
            return []
        out = []
        try:
            for line in CALL_LOG.read_text(encoding="utf-8").splitlines()[-limit:]:
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
        except OSError:
            return []
        return list(reversed(out))

    # ── message resolution (bulk rules) ──
    def _message_for(self, call: IncomingCall) -> str:
        haystack = f"{call.contact} {call.number}".lower()
        for rule in self.rule.contact_rules:
            needle = str(rule.get("match", "")).lower().strip()
            if needle and needle in haystack:
                return str(rule.get("message") or self.rule.message)
        return self.rule.message

    def _should_reply(self, call: IncomingCall) -> bool:
        mode = self.rule.mode
        haystack = f"{call.contact} {call.number}".lower()
        if mode == ReplyMode.OFF.value:
            return False
        if mode == ReplyMode.ALWAYS.value:
            return True
        if mode == ReplyMode.WHITELIST.value:
            return any(w.lower() in haystack for w in self.rule.whitelist)
        if mode == ReplyMode.BLACKLIST.value:
            return not any(b.lower() in haystack for b in self.rule.blacklist)
        if mode == ReplyMode.SCHEDULED.value:
            hour = datetime.now().hour
            start, end = self.rule.schedule_start_hour, self.rule.schedule_end_hour
            return start <= hour < end if start < end else (hour >= start or hour < end)
        return False

    # ── lifecycle ──
    def _pick_backend(self) -> CallBackend:
        for cls in (ADBBackend, FileBackend):
            backend = cls()
            if backend.available():
                log.info("Call backend: %s", backend.name)
                return backend
        return FileBackend()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._backend = self._pick_backend()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="call-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)

    def backend_name(self) -> str:
        return self._backend.name if self._backend else "not-started"

    def _loop(self) -> None:
        while not self._stop.wait(2.0):
            try:
                call = self._backend.get_active_call() if self._backend else None
            except Exception:
                log.exception("Call poll failed")
                continue
            if call and call.ts - self._last_ts > 5:
                self._handle(call)

    def _handle(self, call: IncomingCall) -> None:
        self._last_ts = call.ts
        who = call.contact or call.number or "unknown"

        if not self._should_reply(call):
            self._log(CallEvent(call.number, call.contact, "passed_through", "", time.time()))
            self._notify(f"Call from {who}. Auto-reply is not active for them.")
            return

        message = self._message_for(call)
        sent = self._backend.send_sms(call.number, message) if (self._backend and call.number) else False
        if self.rule.hang_up and self._backend:
            try:
                self._backend.hang_up()
            except Exception:
                pass

        self._log(CallEvent(call.number, call.contact, "auto_replied", message, time.time()))
        if sent:
            self._notify(f"Auto-replied to {who}: '{message}'")
        else:
            self._notify(f"Call from {who}. Rule matched '{message}' but the reply could not be sent.")

    def _log(self, event: CallEvent) -> None:
        if not self.rule.log_calls:
            return
        try:
            CALL_LOG.parent.mkdir(parents=True, exist_ok=True)
            with CALL_LOG.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(asdict(event), ensure_ascii=False) + "\n")
        except Exception:
            log.exception("Could not write call log")

    def _notify(self, text: str) -> None:
        if self._on_notify:
            try:
                self._on_notify(text)
            except Exception:
                pass


call_manager = CallManager()
