import pytest

from app.config import settings
from app.core.tutor import agent
from app.storage import db, files


@pytest.fixture
async def fresh_db():
    await db.init_db()
    yield
    await db.close_db()


async def test_reset_clears_history_but_keeps_lessons(fresh_db):
    uid = 100
    await db.get_or_create_user(uid)
    pid = await db.create_project(uid, "u", "n")
    await db.replace_lessons(pid, [
        {"ordinal": 1, "title": "t", "objectives": ["o"], "file_refs": ["f"]}])
    lesson = await db.get_lesson(pid, 1)
    await db.set_progress(uid, pid, lesson.id, "done")
    await db.add_message(uid, pid, "user", "hi")

    await db.clear_messages(uid, pid)

    assert await db.recent_messages(uid, pid) == []
    assert len(await db.get_lessons(pid)) == 1                     # lessons kept
    assert (await db.get_progress(uid, pid))[lesson.id] == "done"  # progress kept


async def test_delete_removes_rows_dir_and_active_pointer(fresh_db):
    uid = 101
    await db.get_or_create_user(uid)
    pid = await db.create_project(uid, "u", "n")
    await db.set_active_project(uid, pid)
    await db.replace_lessons(pid, [
        {"ordinal": 1, "title": "t", "objectives": [], "file_refs": []}])
    await db.add_message(uid, pid, "user", "hi")
    (files.ensure_project_dir(pid) / "brief.md").write_text("secret keys here")

    await db.delete_project(uid, pid)
    files.delete_project_dir(pid)

    assert await db.get_project(pid) is None
    assert await db.get_lessons(pid) == []
    assert await db.recent_messages(uid, pid) == []
    assert await db.get_active_project(uid) is None
    assert not files.project_dir(pid).exists()


def test_trim_drops_oldest_and_keeps_user_first(monkeypatch):
    monkeypatch.setattr(settings, "context_token_limit", 100)  # tokens
    monkeypatch.setattr(settings, "tutor_max_tokens", 10)
    msgs = [
        {"role": "user", "content": "a" * 1000},
        {"role": "assistant", "content": "b" * 1000},
        {"role": "user", "content": "new question"},
    ]
    out = agent._trim_history("system rules", msgs)
    assert out[-1]["content"] == "new question"   # newest never dropped
    assert out[0]["role"] == "user"               # first must be a user turn
    assert len(out) < 3                            # something was trimmed
