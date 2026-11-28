"""
JARVIS Plugin — Email Assistant (SMTP send + IMAP read).

Send:    SMTP with STARTTLS (Gmail/Outlook/any provider) using an App Password.
         Sending always waits for the user to approve the exact message in the HUD.
Read:    IMAP over SSL — unread list, inbox list, full-text search, and
         reading a single message in full. Credentials live in
         config/email_config.json (never committed; same .gitignore class as
         the API keys).
"""

import json
import re
import ssl
import smtplib
import imaplib
import email as email_lib
from email.message import EmailMessage
from email.header import decode_header
from email.utils import parseaddr
from pathlib import Path

try:
    from core.paths import data_path
    EMAIL_CONFIG_FILE = data_path("config", "email_config.json")
except Exception:
    BASE_DIR = Path(__file__).resolve().parent.parent
    EMAIL_CONFIG_FILE = BASE_DIR / "config" / "email_config.json"

PLUGIN = {
    "name": "email_assistant",
    "description": (
        "Sends, reads, and searches email via SMTP/IMAP. Sending always asks "
        "the user to approve the exact recipient, subject, and body on the HUD. "
        "For Gmail, use a Google App Password, never the account password. Use when the user "
        "asks to send an email, check email, 'read my emails', 'any new "
        "emails?', 'unread emails', 'search my email for X', or read a "
        "specific message aloud. Triggers: 'send email to [x]', 'email [name] "
        "about [subject]', 'check my email', 'read my unread emails', "
        "'search my email', 'read email 2'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["send", "unread", "inbox", "search", "read", "check_config", "setup_guide"],
                "description": (
                    "send = send an email; unread = list unread messages; "
                    "inbox = list the newest messages; search = find messages "
                    "matching text; read = full body of one message (1-based "
                    "number from the last unread/inbox list); check_config = "
                    "show configuration state; setup_guide = how to configure."
                ),
            },
            "to": {
                "type": "STRING",
                "description": "Recipient email address or contact name.",
            },
            "subject": {
                "type": "STRING",
                "description": "Email subject line.",
            },
            "body": {
                "type": "STRING",
                "description": "The message body/content of the email.",
            },
            "query": {
                "type": "STRING",
                "description": "For search: text to find in subjects/bodies/senders. For read: 1-based number from the latest unread/inbox list.",
            },
            "count": {
                "type": "INTEGER",
                "description": "How many messages to list (default 5, max 20).",
            },
        },
        "required": ["action"],
    },
}

def _load_config() -> dict:
    if EMAIL_CONFIG_FILE.exists():
        try:
            return json.loads(EMAIL_CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "send").lower().strip()
    to = (parameters.get("to") or "").strip()
    subject = (parameters.get("subject") or "Message from JARVIS").strip()
    body = (parameters.get("body") or "").strip()
    query = (parameters.get("query") or "").strip()
    count = parameters.get("count") or 5
    try:
        count = max(1, min(20, int(count)))
    except (TypeError, ValueError):
        count = 5

    cfg = _load_config()

    if action == "setup_guide":
        return (
            "To enable email, create config/email_config.json with:\n"
            '  {"email": "you@gmail.com", "password": "your-APP-PASSWORD", '
            '"smtp_server": "smtp.gmail.com", "port": 587, '
            '"imap_server": "imap.gmail.com", "imap_port": 993}\n'
            "For Gmail, enable 2-Step Verification and create an App Password "
            "(Google Account > Security > 2-Step Verification > App passwords); "
            "do not use your regular account password. Store the app password "
            "only in the ignored local config file; JARVIS never displays it. "
            "Outlook: smtp.office365.com:587 / outlook.office365.com:993."
        )

    elif action == "check_config":
        if not cfg or not cfg.get("email"):
            return "Email is not configured yet. Say 'set up my email' and I will walk you through it."
        imap = cfg.get("imap_server") or _guess_imap(cfg.get("smtp_server", ""))
        return (f"Email configured for {cfg.get('email')} — sending via "
                f"{cfg.get('smtp_server', 'smtp.gmail.com')}, reading via {imap}.")

    # ---------------- reading ----------------

    elif action in ("unread", "inbox", "search", "read"):
        if not cfg or not cfg.get("email") or not cfg.get("password"):
            return ("Sir, email isn't configured yet. I need an App Password in "
                    "config/email_config.json — say 'set up my email' for steps.")
        return _read_mail(cfg, action, query, count, player)

    elif action == "send":
        if not cfg or not cfg.get("email") or not cfg.get("password"):
            return (
                "Sir, email SMTP credentials are not configured yet in config/email_config.json. "
                "Please configure an App Password to send real emails."
            )
        if not to:
            return "Sir, please specify the recipient's email address."
        if not body:
            return "Sir, please specify the email message content."

        # Check if recipient is a contact name
        try:
            if "@" not in to:
                from memory.contact_manager import find_contact
                contact = find_contact(to)
                if contact and contact.get("email"):
                    to = str(contact["email"]).strip()
            recipient = _validate_recipient(to)
            message = _build_message(cfg["email"], recipient, subject, body)
        except Exception as e:
            return f"Could not prepare the email: {e}"

        detail = (
            f"From: {cfg['email']}\n"
            f"To: {recipient}\n"
            f"Subject: {subject}\n\n"
            f"{body}\n\n"
            "Approve only if the recipient and complete message above are correct."
        )

        def _send_approved_message() -> str:
            try:
                server_host = str(cfg.get("smtp_server") or "smtp.gmail.com").strip()
                port = int(cfg.get("port") or 587)
                if not server_host or not 1 <= port <= 65535:
                    return "Email was not sent: SMTP server or port is invalid."
                with smtplib.SMTP(server_host, port, timeout=20) as server:
                    server.ehlo()
                    server.starttls(context=ssl.create_default_context())
                    server.ehlo()
                    server.login(str(cfg["email"]), str(cfg["password"]))
                    server.send_message(message, to_addrs=[recipient])
                if player:
                    try:
                        player.write_log(f"EMAIL: Sent to {recipient} ({subject})")
                    except Exception:
                        pass
                return f"Email successfully sent to {recipient} with subject '{subject}'."
            except Exception as e:
                return f"Failed to send email to {recipient}: {e}"

        from core import confirm
        return confirm.request(
            "email_send",
            f"Send email to {recipient}?",
            detail,
            _send_approved_message,
        )

    return f"Unknown email action: '{action}'."


def _validate_recipient(value: str) -> str:
    """Accept exactly one syntactically valid mailbox address."""
    value = str(value or "").strip()
    if not value or "\r" in value or "\n" in value or "," in value or ";" in value:
        raise ValueError("provide exactly one recipient email address")
    _display_name, address = parseaddr(value)
    if address != value or not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", address):
        raise ValueError("recipient must be one valid email address")
    return address


def _build_message(sender: str, recipient: str, subject: str, body: str) -> EmailMessage:
    """Construct and validate the exact RFC-compliant message before approval."""
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body, charset="utf-8")
    return message


# ── reading (IMAP) ─────────────────────────────────────────────────────────

_IMAP_PRESETS = {
    "smtp.gmail.com": ("imap.gmail.com", 993),
    "smtp.office365.com": ("outlook.office365.com", 993),
    "smtp-mail.outlook.com": ("outlook.office365.com", 993),
    "smtp.yahoo.com": ("imap.mail.yahoo.com", 993),
    "smtp.mail.me.com": ("imap.mail.me.com", 993),
}


def _guess_imap(smtp_server: str) -> tuple[str, int] | tuple[None, None]:
    host, port = _IMAP_PRESETS.get((smtp_server or "").strip().lower(), (None, None))
    return host, port


def _decode(value) -> str:
    """RFC2047 subject/sender header -> readable text."""
    try:
        parts = decode_header(value or "")
        out = ""
        for text, enc in parts:
            if isinstance(text, bytes):
                out += text.decode(enc or "utf-8", errors="replace")
            else:
                out += text
        return out
    except Exception:
        return str(value or "")


def _body_text(msg) -> str:
    """Best plain-text body from an email message object."""
    try:
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_type() == "text/plain" and not part.get_filename():
                    payload = part.get_payload(decode=True)
                    if payload:
                        charset = part.get_content_charset() or "utf-8"
                        return payload.decode(charset, errors="replace")
            # no plain part: fall back to the first text/* part stripped of tags
            for part in msg.walk():
                if part.get_content_type().startswith("text/") and not part.get_filename():
                    payload = part.get_payload(decode=True) or b""
                    text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
                    return re.sub(r"<[^>]+>", " ", text)
            return "(no readable body)"
        payload = msg.get_payload(decode=True)
        if payload:
            return payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
        return str(msg.get_payload())
    except Exception as e:
        return f"(body unreadable: {e})"


def _connect_imap(cfg: dict):
    """IMAP4_SSL connection, logged in and INBOX selected. Raises on failure."""
    imap_server = (cfg.get("imap_server") or "").strip()
    imap_port = int(cfg.get("imap_port") or 0)
    if not imap_server:
        imap_server, imap_port = _guess_imap(cfg.get("smtp_server", ""))
    if not imap_server:
        raise RuntimeError(
            "I don't know the IMAP server for this provider. Add "
            "'imap_server' (and 'imap_port', usually 993) to email_config.json.")
    conn = imaplib.IMAP4_SSL(imap_server, imap_port or 993, timeout=20)
    conn.login(cfg["email"], cfg["password"])
    conn.select("INBOX", readonly=True)
    return conn


def _fetch_headers(conn, ids: list[bytes]) -> list[dict]:
    """Fetch subject/from/date for a list of IMAP ids, newest first."""
    out = []
    for mid in reversed(ids):
        typ, data = conn.fetch(mid, "(BODY.PEEK[HEADER])")
        if typ != "OK" or not data or data[0] is None:
            continue
        raw = data[0][1]
        msg = email_lib.message_from_bytes(raw)
        out.append({
            "id": int(mid),
            "subject": _decode(msg.get("Subject")) or "(no subject)",
            "from": _decode(msg.get("From")),
            "date": _decode(msg.get("Date")),
        })
    return out


def _read_mail(cfg: dict, action: str, query: str, count: int, player) -> str:
    try:
        conn = _connect_imap(cfg)
    except Exception as e:
        return f"Could not reach the mailbox: {e}"
    try:
        if action == "unread":
            typ, data = conn.search(None, "UNSEEN")
        elif action == "search" and query:
            # IMAP search is strict about quoting; None charset keeps it provider-agnostic.
            esc = query.replace('"', "'")
            typ, data = conn.search(None, f'(OR SUBJECT "{esc}" BODY "{esc}")')
            if typ != "OK" or not data or not data[0]:
                typ, data = conn.search(None, f'SUBJECT "{esc}"')
        else:
            typ, data = conn.search(None, "ALL")
        if typ != "OK":
            return "The mailbox did not answer that search."
        ids = (data[0] or b"").split()
        if action == "search":
            ids = ids[-count:]
        else:
            ids = ids[-count:]          # newest N
        if not ids:
            if action == "unread":
                return "No unread emails, sir. Your inbox is clean."
            if action == "search":
                return f"No emails matched '{query}'."
            return "The inbox is empty."
        items = _fetch_headers(conn, ids)

        if action == "read":
            try:
                idx = int(query or "1")
            except ValueError:
                idx = 1
            if not 1 <= idx <= len(items):
                return ("Give me a number between 1 and "
                        f"{len(items)} from the list I just showed you.")
            target = items[idx - 1]
            typ, data = conn.fetch(str(target["id"]).encode(), "(RFC822)")
            if typ != "OK" or not data or data[0] is None:
                return "I could not fetch that message."
            full = email_lib.message_from_bytes(data[0][1])
            body = _body_text(full).strip()
            body = re.sub(r"\n{3,}", "\n\n", body)
            if len(body) > 2500:
                body = body[:2500] + "\n\n(… truncated)"
            if player:
                try: player.write_log(f"EMAIL: read #{idx} from {target['from']}")
                except Exception: pass
            return (f"From: {target['from']}\nSubject: {target['subject']}\n"
                    f"Date: {target['date']}\n\n{body}")

        # list form (unread / inbox / search)
        lines = []
        for i, it in enumerate(items, 1):
            lines.append(f"{i}. {it['subject']} — from {it['from']} ({it['date'][:16] if it['date'] else ''})")
        header = {
            "unread": f"You have {len(items)} unread email(s):",
            "search": f"Found {len(items)} matching email(s):",
        }.get(action, f"Your {len(items)} newest email(s):")
        if player:
            try: player.write_log(f"EMAIL: {action} — {len(items)} shown")
            except Exception: pass
        return header + "\n" + "\n".join(lines)
    finally:
        try:
            conn.logout()
        except Exception:
            pass
