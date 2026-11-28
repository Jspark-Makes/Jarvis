"""
JARVIS Database Manager — Persistent SQLite store for tasks, notes, projects,
emails, reminders, calendar events, and automation macros.
"""

import sqlite3
import json
import time
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import List, Dict, Any, Optional

from core.paths import USER_DATA_DIR

BASE_DIR = USER_DATA_DIR
DB_PATH = BASE_DIR / "memory" / "jarvis_data.db"
_lock = Lock()

def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with _lock:
        conn = get_connection()
        cursor = conn.cursor()
        
        # Tasks
        cursor.execute('''CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            priority TEXT DEFAULT 'Medium',
            due_date TEXT DEFAULT '',
            estimated_minutes INTEGER DEFAULT 30,
            status TEXT DEFAULT 'Pending',
            created_at TEXT DEFAULT '',
            category TEXT DEFAULT 'General',
            tags TEXT DEFAULT '[]'
        )''')
        task_columns = {
            row["name"] for row in cursor.execute("PRAGMA table_info(tasks)").fetchall()
        }
        if "estimated_minutes" not in task_columns:
            cursor.execute(
                "ALTER TABLE tasks ADD COLUMN estimated_minutes INTEGER NOT NULL DEFAULT 30"
            )
        
        # Notes
        cursor.execute('''CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            category TEXT DEFAULT 'Personal',
            tags TEXT DEFAULT '[]',
            created_at TEXT DEFAULT '',
            updated_at TEXT DEFAULT '',
            pinned INTEGER DEFAULT 0,
            color TEXT DEFAULT '#FFFFFF'
        )''')
        
        # Projects
        cursor.execute('''CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            status TEXT DEFAULT 'Planning',
            priority TEXT DEFAULT 'Medium',
            start_date TEXT DEFAULT '',
            end_date TEXT DEFAULT '',
            team TEXT DEFAULT '[]',
            milestones TEXT DEFAULT '[]'
        )''')
        
        # Calendar Events
        cursor.execute('''CREATE TABLE IF NOT EXISTS calendar_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            event_date TEXT NOT NULL,
            event_time TEXT DEFAULT '09:00',
            description TEXT DEFAULT '',
            created_at TEXT DEFAULT ''
        )''')
        
        # Macros
        cursor.execute('''CREATE TABLE IF NOT EXISTS macros (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            description TEXT DEFAULT '',
            actions_json TEXT NOT NULL,
            created_at TEXT DEFAULT ''
        )''')
        
        conn.commit()
        conn.close()

init_db()

# ================= Tasks API =================

def add_task(
    title: str,
    description: str = "",
    priority: str = "Medium",
    due_date: str = "",
    category: str = "General",
    tags: list = None,
    estimated_minutes: int = 30,
) -> dict:
    try:
        estimate = int(estimated_minutes)
    except (TypeError, ValueError):
        raise ValueError("Task estimate must be a whole number of minutes.") from None
    if estimate < 1 or estimate > 100_800:
        raise ValueError("Task estimate must be between 1 minute and 70 days.")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    tags_json = json.dumps(tags or [])
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            '''INSERT INTO tasks
               (title, description, priority, due_date, estimated_minutes, status, created_at, category, tags)
               VALUES (?, ?, ?, ?, ?, 'Pending', ?, ?, ?)''',
            (title.strip(), description.strip(), priority.capitalize(), due_date.strip(),
             estimate, now, category.strip(), tags_json)
        )
        task_id = cur.lastrowid
        conn.commit()
        conn.close()
    return {
        "id": task_id, "title": title, "status": "Pending", "priority": priority,
        "due_date": due_date, "estimated_minutes": estimate,
    }

def list_tasks(status: str = None, category: str = None) -> list:
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        query = "SELECT * FROM tasks WHERE 1=1"
        params = []
        if status:
            query += " AND status = ?"
            params.append(status.capitalize())
        if category:
            query += " AND category LIKE ?"
            params.append(f"%{category}%")
        query += " ORDER BY id DESC"
        cur.execute(query, params)
        rows = cur.fetchall()
        tasks = [dict(r) for r in rows]
        conn.close()
    return tasks

def complete_task(task_id_or_title: str) -> bool:
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        if str(task_id_or_title).isdigit():
            cur.execute("UPDATE tasks SET status = 'Completed' WHERE id = ?", (int(task_id_or_title),))
        else:
            cur.execute("UPDATE tasks SET status = 'Completed' WHERE title LIKE ?", (f"%{task_id_or_title}%",))
        updated = cur.rowcount > 0
        conn.commit()
        conn.close()
    return updated

def delete_task(task_id_or_title: str) -> bool:
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        if str(task_id_or_title).isdigit():
            cur.execute("DELETE FROM tasks WHERE id = ?", (int(task_id_or_title),))
        else:
            cur.execute("DELETE FROM tasks WHERE title LIKE ?", (f"%{task_id_or_title}%",))
        deleted = cur.rowcount > 0
        conn.commit()
        conn.close()
    return deleted

def update_task_title(task_id: int, title: str) -> bool:
    title = (title or "").strip()
    if not title:
        return False
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute("UPDATE tasks SET title = ? WHERE id = ?", (title, int(task_id)))
        changed = cur.rowcount > 0
        conn.commit()
        conn.close()
    return changed
# ================= Notes API =================

def add_note(title: str, content: str, category: str = "Personal", pinned: bool = False) -> dict:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            '''INSERT INTO notes (title, content, category, tags, created_at, updated_at, pinned, color)
               VALUES (?, ?, ?, '[]', ?, ?, ?, '#FFFFFF')''',
            (title.strip(), content.strip(), category.strip(), now, now, 1 if pinned else 0)
        )
        note_id = cur.lastrowid
        conn.commit()
        conn.close()
    return {"id": note_id, "title": title, "category": category}

def search_notes(query: str = "") -> list:
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        if query:
            cur.execute("SELECT * FROM notes WHERE title LIKE ? OR content LIKE ? OR category LIKE ? ORDER BY pinned DESC, id DESC",
                        (f"%{query}%", f"%{query}%", f"%{query}%"))
        else:
            cur.execute("SELECT * FROM notes ORDER BY pinned DESC, id DESC")
        rows = cur.fetchall()
        notes = [dict(r) for r in rows]
        conn.close()
    return notes

def delete_note(note_id_or_title: str) -> bool:
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        if str(note_id_or_title).isdigit():
            cur.execute("DELETE FROM notes WHERE id = ?", (int(note_id_or_title),))
        else:
            cur.execute("DELETE FROM notes WHERE title LIKE ?", (f"%{note_id_or_title}%",))
        deleted = cur.rowcount > 0
        conn.commit()
        conn.close()
    return deleted

# ================= Projects API =================

def add_project(name: str, description: str = "", priority: str = "Medium", end_date: str = "") -> dict:
    now = datetime.now().strftime("%Y-%m-%d")
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            '''INSERT INTO projects (name, description, status, priority, start_date, end_date, team, milestones)
               VALUES (?, ?, 'Planning', ?, ?, ?, '[]', '[]')''',
            (name.strip(), description.strip(), priority.capitalize(), now, end_date.strip())
        )
        proj_id = cur.lastrowid
        conn.commit()
        conn.close()
    return {"id": proj_id, "name": name, "status": "Planning", "priority": priority}

def list_projects() -> list:
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute("SELECT * FROM projects ORDER BY id DESC")
        rows = cur.fetchall()
        projs = [dict(r) for r in rows]
        conn.close()
    return projs

# ================= Calendar Events API =================

def add_event(title: str, event_date: str, event_time: str = "09:00", description: str = "") -> dict:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            '''INSERT INTO calendar_events (title, event_date, event_time, description, created_at)
               VALUES (?, ?, ?, ?, ?)''',
            (title.strip(), event_date.strip(), event_time.strip(), description.strip(), now)
        )
        ev_id = cur.lastrowid
        conn.commit()
        conn.close()
    return {"id": ev_id, "title": title, "date": event_date, "time": event_time}

def list_events(target_date: str = None) -> list:
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        if target_date:
            cur.execute("SELECT * FROM calendar_events WHERE event_date = ? ORDER BY event_time ASC", (target_date,))
        else:
            cur.execute("SELECT * FROM calendar_events ORDER BY event_date ASC, event_time ASC")
        rows = cur.fetchall()
        evs = [dict(r) for r in rows]
        conn.close()
    return evs

# ================= Macros API =================

def save_macro(name: str, actions: list, description: str = "") -> bool:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            '''INSERT OR REPLACE INTO macros (name, description, actions_json, created_at)
               VALUES (?, ?, ?, ?)''',
            (name.strip(), description.strip(), json.dumps(actions), now)
        )
        conn.commit()
        conn.close()
    return True

def get_macro(name: str) -> Optional[dict]:
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute("SELECT * FROM macros WHERE name = ?", (name.strip(),))
        row = cur.fetchone()
        conn.close()
    if row:
        d = dict(row)
        d["actions"] = json.loads(d["actions_json"])
        return d
    return None

def list_macros() -> list:
    with _lock:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute("SELECT id, name, description, created_at FROM macros ORDER BY name ASC")
        rows = cur.fetchall()
        res = [dict(r) for r in rows]
        conn.close()
    return res
