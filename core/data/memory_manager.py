"Backend-owned memory CRUD facade using JARVIS's existing long-term memory."""
from memory.memory_manager import all_entries_for_ui, remember as _remember, forget as _forget

def list_all() -> list[dict]:
    return all_entries_for_ui()

def remember(text: str, collection: str = "notes") -> dict:
    key = "memory_" + str(abs(hash(text)))
    _remember(key, text, collection)
    return {"key": key, "value": text, "category": collection}

def forget(category: str, key: str) -> bool:
    result = _forget(key, category)
    return result.startswith("Forgotten:")

def stats() -> dict:
    items = list_all()
    return {"total": len(items), "collections": {c: sum(1 for x in items if x["category"] == c) for c in {x["category"] for x in items}}}
