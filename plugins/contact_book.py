"""
JARVIS Plugin — Contact Book & Address Directory.

Provides voice and text control over user contacts: finding phone numbers,
adding new contacts, listing, and resolving relationships for messaging and calls.
"""

from typing import Dict, Any
from memory.contact_manager import (
    find_contact,
    add_contact,
    list_contacts,
    delete_contact,
)

PLUGIN = {
    "name": "contact_book",
    "description": (
        "Manages the user's contacts and address book. Use this tool when the user "
        "asks to find a contact, look up someone's phone number or details, save or add "
        "a new contact, list contacts, or delete a contact. "
        "Triggers: 'find contact [name]', 'what is [name] phone number', 'add [name] to contacts', "
        "'list contacts', 'show my contacts'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["find", "add", "list", "delete"],
                "description": "The action to perform: find, add, list, or delete.",
            },
            "name": {
                "type": "STRING",
                "description": "Name, alias, relationship, or phone number to search for or modify.",
            },
            "phone": {
                "type": "STRING",
                "description": "Phone number for the contact when adding or updating.",
            },
            "relationship": {
                "type": "STRING",
                "description": "Relationship or role (e.g. 'friend', 'boss', 'mother', 'colleague').",
            },
            "email": {
                "type": "STRING",
                "description": "Email address for the contact.",
            },
            "notes": {
                "type": "STRING",
                "description": "Additional notes about the contact.",
            },
        },
        "required": ["action"],
    },
}

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = (parameters.get("action") or "find").lower().strip()
    name = (parameters.get("name") or "").strip()
    phone = (parameters.get("phone") or "").strip()
    relationship = (parameters.get("relationship") or "").strip()
    email = (parameters.get("email") or "").strip()
    notes = (parameters.get("notes") or "").strip()

    if action == "find":
        if not name:
            return "Sir, please provide the name or relation of the contact to find."
        c = find_contact(name)
        if not c:
            return f"No contact found matching '{name}' in your directory."
        
        info_parts = [f"Contact: {c.get('name')}"]
        if c.get("phone"):
            info_parts.append(f"Phone: {c.get('phone')}")
        if c.get("relationship"):
            info_parts.append(f"Relationship: {c.get('relationship')}")
        if c.get("company"):
            info_parts.append(f"Company: {c.get('company')}")
        if c.get("email"):
            info_parts.append(f"Email: {c.get('email')}")
        if c.get("notes"):
            info_parts.append(f"Notes: {c.get('notes')}")
        
        result_text = " | ".join(info_parts)
        if player:
            try:
                player.write_log(f"CONTACT: {c.get('name')} ({c.get('phone') or 'no phone'})")
            except Exception:
                pass
        return result_text

    elif action == "add":
        if not name:
            return "Sir, please provide at least a name for the new contact."
        c = add_contact(
            name=name,
            phone=phone,
            relationship=relationship,
            email=email,
            notes=notes,
        )
        msg = f"Contact '{c['name']}' saved successfully"
        if c.get("phone"):
            msg += f" with phone {c['phone']}."
        else:
            msg += "."
        if player:
            try:
                player.write_log(f"CONTACT ADDED: {c['name']}")
            except Exception:
                pass
        return msg

    elif action == "list":
        contacts = list_contacts(name)
        if not contacts:
            return "You have no saved contacts in your address book."
        lines = []
        for c in contacts[:15]:
            p = f" ({c['phone']})" if c.get("phone") else ""
            r = f" [{c['relationship']}]" if c.get("relationship") else ""
            lines.append(f"• {c['name']}{r}{p}")
        summary = "Contacts found:\n" + "\n".join(lines)
        if player:
            try:
                player.write_log(f"CONTACTS: Listed {len(contacts)} contacts.")
            except Exception:
                pass
        return summary

    elif action == "delete":
        if not name:
            return "Please specify the contact name to remove."
        if delete_contact(name):
            return f"Contact '{name}' removed from your directory."
        return f"Could not find contact '{name}' to delete."

    return f"Unknown action: '{action}'."
