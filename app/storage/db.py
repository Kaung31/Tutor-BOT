"""SQLite storage. One shared aiosqlite connection (writes serialize through it),
WAL + busy timeout so concurrent ingestion/tutor tasks don't hit 'database is locked'."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import aiosqlite

from app.config import settings
from app.core.models import Lesson, Project

_db: aiosqlite.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,
  active_project_id INTEGER
);
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  repo_url TEXT NOT NULL,
  name TEXT NOT NULL,
  status TEXT NOT NULL,
  fail_reason TEXT,
  dir_path TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lessons (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  ordinal INTEGER NOT NULL,
  title TEXT NOT NULL,
  objectives TEXT NOT NULL,
  file_refs TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS progress (
  user_id INTEGER NOT NULL,
  project_id INTEGER NOT NULL,
  lesson_id INTEGER NOT NULL,
  status TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (user_id, project_id, lesson_id)
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  project_id INTEGER,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER,
  project_id INTEGER,
  model TEXT,
  input_tokens INTEGER DEFAULT 0,
  output_tokens INTEGER DEFAULT 0,
  created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def init_db() -> None:
    global _db
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    _db = await aiosqlite.connect(settings.db_path)
    _db.row_factory = aiosqlite.Row
    await _db.execute("PRAGMA journal_mode=WAL")
    await _db.execute("PRAGMA busy_timeout=5000")
    await _db.execute("PRAGMA foreign_keys=ON")
    await _db.executescript(SCHEMA)
    await _db.commit()


async def close_db() -> None:
    if _db:
        await _db.close()


def _conn() -> aiosqlite.Connection:
    assert _db is not None, "init_db() not called"
    return _db


# --- users ---
async def get_or_create_user(user_id: int) -> None:
    await _conn().execute(
        "INSERT OR IGNORE INTO users (id, created_at) VALUES (?, ?)",
        (user_id, _now()),
    )
    await _conn().commit()


async def set_active_project(user_id: int, project_id: int) -> None:
    await _conn().execute(
        "UPDATE users SET active_project_id=? WHERE id=?", (project_id, user_id)
    )
    await _conn().commit()


async def get_active_project(user_id: int) -> Project | None:
    cur = await _conn().execute(
        "SELECT active_project_id FROM users WHERE id=?", (user_id,)
    )
    row = await cur.fetchone()
    if not row or row["active_project_id"] is None:
        return None
    return await get_project(row["active_project_id"])


# --- projects ---
async def create_project(user_id: int, repo_url: str, name: str) -> int:
    cur = await _conn().execute(
        "INSERT INTO projects (user_id, repo_url, name, status, dir_path, created_at) "
        "VALUES (?, ?, ?, 'pending', '', ?)",
        (user_id, repo_url, name, _now()),
    )
    pid = cur.lastrowid
    dir_path = str(settings.projects_dir / str(pid))
    await _conn().execute("UPDATE projects SET dir_path=? WHERE id=?", (dir_path, pid))
    await _conn().commit()
    return pid


def _row_to_project(row: aiosqlite.Row) -> Project:
    return Project(
        id=row["id"], user_id=row["user_id"], repo_url=row["repo_url"],
        name=row["name"], status=row["status"], dir_path=row["dir_path"],
        created_at=row["created_at"], fail_reason=row["fail_reason"],
    )


async def get_project(project_id: int) -> Project | None:
    cur = await _conn().execute("SELECT * FROM projects WHERE id=?", (project_id,))
    row = await cur.fetchone()
    return _row_to_project(row) if row else None


async def clear_messages(user_id: int, project_id: int) -> None:
    """/reset — wipe conversation history, keep project + lesson progress."""
    await _conn().execute(
        "DELETE FROM messages WHERE user_id=? AND project_id=?", (user_id, project_id))
    await _conn().commit()


async def delete_project(user_id: int, project_id: int) -> None:
    """/delete — actually remove the project's rows (children first for FK). The
    on-disk repo/brief/lessons dir is removed separately by files.delete_project_dir."""
    c = _conn()
    await c.execute("DELETE FROM lessons WHERE project_id=?", (project_id,))
    await c.execute("DELETE FROM progress WHERE project_id=? AND user_id=?",
                    (project_id, user_id))
    await c.execute("DELETE FROM messages WHERE project_id=? AND user_id=?",
                    (project_id, user_id))
    await c.execute("DELETE FROM usage WHERE project_id=?", (project_id,))
    await c.execute("DELETE FROM projects WHERE id=? AND user_id=?",
                    (project_id, user_id))
    await c.execute("UPDATE users SET active_project_id=NULL "
                    "WHERE id=? AND active_project_id=?", (user_id, project_id))
    await c.commit()


async def get_project_by_url(user_id: int, repo_url: str) -> Project | None:
    cur = await _conn().execute(
        "SELECT * FROM projects WHERE user_id=? AND repo_url=? ORDER BY id DESC LIMIT 1",
        (user_id, repo_url),
    )
    row = await cur.fetchone()
    return _row_to_project(row) if row else None


async def list_projects(user_id: int) -> list[Project]:
    cur = await _conn().execute(
        "SELECT * FROM projects WHERE user_id=? ORDER BY id", (user_id,)
    )
    return [_row_to_project(r) for r in await cur.fetchall()]


async def update_project(project_id: int, *, status: str, name: str | None = None,
                         fail_reason: str | None = None) -> None:
    if name is not None:
        await _conn().execute(
            "UPDATE projects SET status=?, name=?, fail_reason=? WHERE id=?",
            (status, name, fail_reason, project_id),
        )
    else:
        await _conn().execute(
            "UPDATE projects SET status=?, fail_reason=? WHERE id=?",
            (status, fail_reason, project_id),
        )
    await _conn().commit()


# --- lessons ---
async def replace_lessons(project_id: int, lessons: list[dict]) -> None:
    """lessons: [{ordinal, title, objectives:[...], file_refs:[...]}]. Replaces all."""
    await _conn().execute("DELETE FROM lessons WHERE project_id=?", (project_id,))
    for les in lessons:
        await _conn().execute(
            "INSERT INTO lessons (project_id, ordinal, title, objectives, file_refs) "
            "VALUES (?, ?, ?, ?, ?)",
            (project_id, les["ordinal"], les["title"],
             json.dumps(les["objectives"]), json.dumps(les["file_refs"])),
        )
    await _conn().commit()


def _row_to_lesson(row: aiosqlite.Row) -> Lesson:
    return Lesson(
        id=row["id"], project_id=row["project_id"], ordinal=row["ordinal"],
        title=row["title"], objectives=json.loads(row["objectives"]),
        file_refs=json.loads(row["file_refs"]),
    )


async def get_lessons(project_id: int) -> list[Lesson]:
    cur = await _conn().execute(
        "SELECT * FROM lessons WHERE project_id=? ORDER BY ordinal", (project_id,)
    )
    return [_row_to_lesson(r) for r in await cur.fetchall()]


async def get_lesson(project_id: int, ordinal: int) -> Lesson | None:
    cur = await _conn().execute(
        "SELECT * FROM lessons WHERE project_id=? AND ordinal=?", (project_id, ordinal)
    )
    row = await cur.fetchone()
    return _row_to_lesson(row) if row else None


# --- progress ---
async def set_progress(user_id: int, project_id: int, lesson_id: int, status: str) -> None:
    await _conn().execute(
        "INSERT INTO progress (user_id, project_id, lesson_id, status, updated_at) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id, project_id, lesson_id) "
        "DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at",
        (user_id, project_id, lesson_id, status, _now()),
    )
    await _conn().commit()


async def get_progress(user_id: int, project_id: int) -> dict[int, str]:
    """Returns {lesson_id: status}."""
    cur = await _conn().execute(
        "SELECT lesson_id, status FROM progress WHERE user_id=? AND project_id=?",
        (user_id, project_id),
    )
    return {r["lesson_id"]: r["status"] for r in await cur.fetchall()}


# --- messages ---
async def add_message(user_id: int, project_id: int | None, role: str, content: str) -> None:
    await _conn().execute(
        "INSERT INTO messages (user_id, project_id, role, content, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (user_id, project_id, role, content, _now()),
    )
    await _conn().commit()


async def recent_messages(user_id: int, project_id: int, limit: int = 20) -> list[dict]:
    cur = await _conn().execute(
        "SELECT role, content FROM messages WHERE user_id=? AND project_id=? "
        "ORDER BY id DESC LIMIT ?",
        (user_id, project_id, limit),
    )
    rows = await cur.fetchall()
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


# --- usage / budget ---
async def record_usage(user_id: int, project_id: int | None, model: str,
                       input_tokens: int, output_tokens: int) -> None:
    await _conn().execute(
        "INSERT INTO usage (user_id, project_id, model, input_tokens, output_tokens, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, project_id, model, input_tokens, output_tokens, _now()),
    )
    await _conn().commit()


async def tokens_used_today(user_id: int) -> int:
    cur = await _conn().execute(
        "SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS t FROM usage "
        "WHERE user_id=? AND created_at >= date('now')",
        (user_id,),
    )
    row = await cur.fetchone()
    return int(row["t"])
