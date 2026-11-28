"""
JARVIS Contact Manager — Persistent contacts directory with smart search,
relationship resolution, and WhatsApp communication formatting.
"""

import json
import re
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Optional, List, Dict, Any

try:
    from memory.memory_manager import load_memory
except ImportError:
    def load_memory():
        return {}

from core.paths import USER_DATA_DIR

BASE_DIR = USER_DATA_DIR
CONTACTS_FILE = BASE_DIR / "memory" / "contacts.json"
_lock = Lock()

def _load_raw() -> List[Dict[str, Any]]:
    if not CONTACTS_FILE.exists():
        return []
    with _lock:
        try:
            data = json.loads(CONTACTS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
            elif isinstance(data, dict) and "contacts" in data:
                return data["contacts"]
            return []
        except Exception as e:
            print(f"[ContactManager] ⚠️ Error reading contacts: {e}")
            return []

def _save_raw(contacts: List[Dict[str, Any]]) -> None:
    CONTACTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        try:
            CONTACTS_FILE.write_text(
                json.dumps(contacts, indent=2, ensure_ascii=False),
                encoding="utf-8"
            )
        except Exception as e:
            print(f"[ContactManager] ⚠️ Error saving contacts: {e}")

def clean_phone_number(phone: str) -> str:
    """Strip spaces, dashes, brackets, leaving leading + and digits."""
    if not phone:
        return ""
    phone = phone.strip()
    has_plus = phone.startswith("+")
    digits = re.sub(r"[^\d]", "", phone)
    return f"+{digits}" if has_plus else digits

def format_whatsapp_number(phone: str) -> str:
    """Format phone number for WhatsApp deep link (digits only with country code)."""
    digits = re.sub(r"[^\d]", "", phone or "")
    return digits

def list_contacts(query: str = "") -> List[Dict[str, Any]]:
    """List all contacts, optionally filtered by a search query."""
    contacts = _load_raw()
    if not query:
        return contacts
    q = query.lower().strip()
    return [
        c for c in contacts
        if q in c.get("name", "").lower()
        or q in c.get("relationship", "").lower()
        or q in c.get("phone", "").lower()
        or any(q in t.lower() for t in c.get("tags", []))
    ]

def find_contact(query: str) -> Optional[Dict[str, Any]]:
    """
    Smart contact lookup:
    1. Exact name match (case-insensitive)
    2. Relationship match (e.g. 'mom' -> mother, 'boss')
    3. Tag or alias match
    4. Partial name match ('alex' -> 'Alex Smith')
    5. Fallback to JARVIS long-term memory 'relationships'
    6. If query is a phone number, returns a synthetic contact
    """
    if not query:
        return None
    raw = query.strip()
    q = raw.lower()

    # Check if direct phone number
    digits_only = re.sub(r"[^\d]", "", raw)
    if (raw.startswith("+") and len(digits_only) >= 7) or (raw.isdigit() and len(raw) >= 7):
        return {
            "name": raw,
            "phone": clean_phone_number(raw),
            "relationship": "direct_number",
            "notes": "Direct phone input",
            "tags": ["phone"],
            "last_contact": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }

    contacts = _load_raw()

    # 1. Exact name match
    for c in contacts:
        if c.get("name", "").lower() == q:
            return c

    # 2. Relationship / alias match
    _RELATION_SYNONYMS = {
        "mom": ["mother", "mom", "mama"],
        "mother": ["mother", "mom", "mama"],
        "dad": ["father", "dad", "papa"],
        "father": ["father", "dad", "papa"],
        "bro": ["brother", "bro"],
        "brother": ["brother", "bro"],
        "sis": ["sister", "sis"],
        "sister": ["sister", "sis"],
        "boss": ["boss", "manager", "lead"],
        "wife": ["wife", "spouse", "partner"],
        "husband": ["husband", "spouse", "partner"],
    }

    synonyms = _RELATION_SYNONYMS.get(q, [q])
    for c in contacts:
        rel = c.get("relationship", "").lower()
        if rel and any(s in rel for s in synonyms):
            return c
        for tag in c.get("tags", []):
            if any(s == tag.lower() for s in synonyms):
                return c

    # 3. Partial / prefix name match
    for c in contacts:
        name_lower = c.get("name", "").lower()
        if q in name_lower or name_lower.startswith(q):
            return c

    # 4. Check JARVIS long-term memory
    try:
        mem = load_memory()
        relationships = mem.get("relationships", {})
        if isinstance(relationships, dict):
            for rel_key, rel_entry in relationships.items():
                val = rel_entry.get("value", "") if isinstance(rel_entry, dict) else str(rel_entry)
                if q in rel_key.lower() or any(s in rel_key.lower() for s in synonyms):
                    # Found relation in long-term memory, look up that name
                    sub_c = find_contact(val)
                    if sub_c:
                        return sub_c
                    return {
                        "name": val,
                        "phone": "",
                        "relationship": rel_key,
                        "notes": f"Resolved from long-term memory ({rel_key})",
                        "tags": ["memory"],
                    }
    except Exception as err:
        print(f"[ContactManager] Long-term memory lookup error: {err}")

    # Not found
    return None

def add_contact(
    name: str,
    phone: str = "",
    relationship: str = "",
    email: str = "",
    company: str = "",
    notes: str = "",
    tags: Optional[List[str]] = None
) -> Dict[str, Any]:
    """Add a new contact or update existing if name matches."""
    contacts = _load_raw()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    
    clean_phone = clean_phone_number(phone)
    tags_list = [t.strip() for t in (tags or []) if t.strip()]
    if relationship and relationship.lower() not in [t.lower() for t in tags_list]:
        tags_list.append(relationship.lower())

    for idx, c in enumerate(contacts):
        if c.get("name", "").lower() == name.lower().strip():
            # Update existing
            c["phone"] = clean_phone or c.get("phone", "")
            c["relationship"] = relationship or c.get("relationship", "")
            c["email"] = email or c.get("email", "")
            c["company"] = company or c.get("company", "")
            c["notes"] = notes or c.get("notes", "")
            c["tags"] = list(set(c.get("tags", []) + tags_list))
            c["updated_at"] = now_str
            _save_raw(contacts)
            return c

    new_contact = {
        "name": name.strip(),
        "phone": clean_phone,
        "relationship": relationship.strip(),
        "email": email.strip(),
        "company": company.strip(),
        "notes": notes.strip(),
        "tags": tags_list,
        "created_at": now_str,
        "last_contact": now_str,
    }
    contacts.append(new_contact)
    _save_raw(contacts)
    return new_contact

def delete_contact(name: str) -> bool:
    """Delete a contact by name."""
    contacts = _load_raw()
    initial_len = len(contacts)
    contacts = [c for c in contacts if c.get("name", "").lower() != name.lower().strip()]
    if len(contacts) < initial_len:
        _save_raw(contacts)
        return True
    return False

def record_last_contact(name_or_phone: str) -> None:
    """Update last_contact timestamp for a contact."""
    c = find_contact(name_or_phone)
    if not c:
        return
    contacts = _load_raw()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    for item in contacts:
        if item.get("name") == c.get("name"):
            item["last_contact"] = now_str
            break
    _save_raw(contacts)
