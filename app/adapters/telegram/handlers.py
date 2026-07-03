"""Telegram command + message handlers. Thin: validate, route to core, render.
No business logic lives here — the tutor and pipeline own that."""
from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)

from app.adapters.telegram import rendering
from app.config import settings
from app.core.ingestion import cloner, doc_collector, pipeline
from app.core.tutor import agent
from app.llm.client import LLMError
from app.storage import db, files

log = logging.getLogger(__name__)
router = Router()

URL_RE = re.compile(r"https?://(?:github|gitlab)\.com/\S+")
DOC_EXTS = {".pdf", ".md", ".txt", ".docx"}

START_TEXT = (
    "👋 I'm your project tutor. Paste a public GitHub/GitLab URL and I'll read "
    "your project, then teach you how it works.\n\n"
    "• Send a repo URL (or /learn <url>) to begin\n"
    "• /lessons — your course\n• /refresh — re-read after you've changed code\n"
    "• /projects — switch project\n• /progress — your progress\n"
    "• /reset — clear our chat (keeps lesson progress)\n"
    "• /delete — remove a project for good\n• /help\n\n"
    "You can also upload a .zip (for private repos) or docs (pdf/md/txt/docx)."
)


def _kb(*rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows
    ])


def _lesson_kb() -> InlineKeyboardMarkup:
    return _kb([("Continue ▶️", "cont"), ("Explain again 🔁", "again")],
               [("Quiz me ❓", "quiz"), ("Next lesson ⏭", "next")])


# --------------------------------------------------------------------------- #
@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    await db.get_or_create_user(message.from_user.id)
    await message.answer(START_TEXT)


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(START_TEXT)


@router.message(Command("learn"))
async def cmd_learn(message: Message) -> None:
    m = URL_RE.search(message.text or "")
    if not m:
        await message.answer("Usage: /learn <public github/gitlab url>")
        return
    await _begin_ingest(message, m.group(0))


@router.message(Command("refresh"))
async def cmd_refresh(message: Message) -> None:
    await db.get_or_create_user(message.from_user.id)
    project = await db.get_active_project(message.from_user.id)
    if not project:
        await message.answer("No active project to refresh. Send a repo URL first.")
        return
    await message.answer(f"🔄 Re-reading <b>{project.name}</b>…", parse_mode="HTML")
    _spawn_ingest(message, project.id, message.from_user.id, url=project.repo_url)


@router.message(Command("lessons"))
async def cmd_lessons(message: Message) -> None:
    project = await db.get_active_project(message.from_user.id)
    if not project or project.status != "ready":
        await message.answer("No ready project yet. Send a repo URL to start.")
        return
    lessons = await db.get_lessons(project.id)
    progress = await db.get_progress(message.from_user.id, project.id)
    marks = {"done": "✅", "in_progress": "▶️"}
    lines = [f"📚 <b>{project.name}</b>"]
    rows = []
    for l in lessons:
        mark = marks.get(progress.get(l.id, ""), "⭕")
        lines.append(f"{mark} {l.ordinal}. {l.title}")
        rows.append([(f"Lesson {l.ordinal}", f"lesson:{l.ordinal}")])
    await message.answer("\n".join(lines), parse_mode="HTML", reply_markup=_kb(*rows))


@router.message(Command("progress"))
async def cmd_progress(message: Message) -> None:
    project = await db.get_active_project(message.from_user.id)
    if not project:
        await message.answer("No active project yet.")
        return
    lessons = await db.get_lessons(project.id)
    progress = await db.get_progress(message.from_user.id, project.id)
    done = sum(1 for l in lessons if progress.get(l.id) == "done")
    await message.answer(f"📈 {project.name}: {done}/{len(lessons)} lessons done.")


@router.message(Command("projects"))
async def cmd_projects(message: Message) -> None:
    projects = await db.list_projects(message.from_user.id)
    if not projects:
        await message.answer("No projects yet. Send a repo URL to start.")
        return
    rows = [[(f"{p.name} ({p.status})", f"switch:{p.id}")] for p in projects]
    await message.answer("Your projects — tap to switch:", reply_markup=_kb(*rows))


@router.message(Command("reset"))
async def cmd_reset(message: Message) -> None:
    await db.get_or_create_user(message.from_user.id)
    project = await db.get_active_project(message.from_user.id)
    if not project:
        await message.answer("No active project.")
        return
    await db.clear_messages(message.from_user.id, project.id)
    await message.answer(
        f"🧹 Cleared our conversation for <b>{project.name}</b>. "
        "Lesson progress kept.", parse_mode="HTML")


@router.message(Command("delete"))
async def cmd_delete(message: Message) -> None:
    await db.get_or_create_user(message.from_user.id)
    project = await db.get_active_project(message.from_user.id)
    if not project:
        await message.answer("No active project to delete.")
        return
    await message.answer(
        f"⚠️ Delete <b>{project.name}</b> permanently? This removes the repo copy, "
        "brief, lessons, and our chat history — can't be undone.", parse_mode="HTML",
        reply_markup=_kb([("Delete forever 🗑", f"del:{project.id}"),
                          ("Cancel", "cancel")]))


# --- document uploads ------------------------------------------------------ #
@router.message(F.document)
async def on_document(message: Message) -> None:
    await db.get_or_create_user(message.from_user.id)
    doc = message.document
    suffix = Path(doc.file_name or "").suffix.lower()

    if suffix == ".zip":
        await _begin_zip_ingest(message, doc)
        return
    if suffix not in DOC_EXTS:
        await message.answer("I accept .zip repos or .pdf/.md/.txt/.docx docs.")
        return

    project = await db.get_active_project(message.from_user.id)
    if not project:
        await message.answer("Send me a repo URL first, then upload docs for it.")
        return
    await _save_doc(message, doc, project.id)
    await message.answer(
        f"📎 Saved <b>{doc.file_name}</b> to {project.name}. "
        "Run /refresh to fold it into the analysis.", parse_mode="HTML")


# --- plain messages -> tutor ----------------------------------------------- #
@router.message(F.text)
async def on_text(message: Message) -> None:
    await db.get_or_create_user(message.from_user.id)
    text = message.text or ""

    url = URL_RE.search(text)
    if url:
        await _begin_ingest(message, url.group(0))
        return

    project = await db.get_active_project(message.from_user.id)
    if not project:
        await message.answer("Paste a public repo URL and I'll get started. /help")
        return
    if project.status == "ingesting":
        await message.answer("📖 Still reading your project — about a minute left.")
        return
    if project.status != "ready":
        reason = project.fail_reason or "ingestion didn't finish"
        await message.answer(f"That project isn't ready ({reason}). Try /refresh.")
        return

    await _run_tutor(message, project.id, text)


# --- callbacks ------------------------------------------------------------- #
@router.callback_query(F.data.startswith("lesson:"))
async def cb_lesson(cb: CallbackQuery) -> None:
    ordinal = int(cb.data.split(":")[1])
    project = await db.get_active_project(cb.from_user.id)
    await cb.answer()
    if project and project.status == "ready":
        lesson = await db.get_lesson(project.id, ordinal)
        if lesson:  # mark active now so CURRENT STATE is reliable
            await db.set_progress(cb.from_user.id, project.id, lesson.id, "in_progress")
        await _run_tutor(cb.message, project.id,
                         f"[User started lesson {ordinal}]", user_id=cb.from_user.id,
                         lesson_kb=True)


@router.callback_query(F.data.startswith("switch:"))
async def cb_switch(cb: CallbackQuery) -> None:
    pid = int(cb.data.split(":")[1])
    await db.set_active_project(cb.from_user.id, pid)
    project = await db.get_project(pid)
    await cb.answer("Switched")
    await cb.message.answer(f"Active project: <b>{project.name}</b>", parse_mode="HTML")


@router.callback_query(F.data.startswith("refresh:"))
async def cb_refresh(cb: CallbackQuery) -> None:
    pid = int(cb.data.split(":")[1])
    project = await db.get_project(pid)
    await cb.answer("Refreshing")
    await cb.message.answer(f"🔄 Re-reading <b>{project.name}</b>…", parse_mode="HTML")
    _spawn_ingest(cb.message, pid, cb.from_user.id, url=project.repo_url)


@router.callback_query(F.data.startswith("del:"))
async def cb_delete(cb: CallbackQuery) -> None:
    pid = int(cb.data.split(":")[1])
    project = await db.get_project(pid)
    await cb.answer()
    if not project or project.user_id != cb.from_user.id:
        await cb.message.answer("That project is already gone.")
        return
    await db.delete_project(cb.from_user.id, pid)
    files.delete_project_dir(pid)
    await cb.message.answer(
        f"🗑 Deleted <b>{project.name}</b> and every copy of it. "
        "Send a repo URL to start again.", parse_mode="HTML")


@router.callback_query(F.data == "cancel")
async def cb_cancel(cb: CallbackQuery) -> None:
    await cb.answer("Cancelled")


_SYNTHETIC = {"cont": "Continue with the lesson.",
              "again": "I don't fully get it — explain again, differently.",
              "quiz": "Quiz me on what we just covered.",
              "next": "I'm done with this lesson — move to the next one."}


@router.callback_query(F.data.in_(_SYNTHETIC))
async def cb_lesson_action(cb: CallbackQuery) -> None:
    project = await db.get_active_project(cb.from_user.id)
    await cb.answer()
    if project and project.status == "ready":
        await _run_tutor(cb.message, project.id, _SYNTHETIC[cb.data],
                         user_id=cb.from_user.id, lesson_kb=True)


# --- helpers --------------------------------------------------------------- #
async def _run_tutor(message: Message, project_id: int, text: str,
                     user_id: int | None = None, lesson_kb: bool = False) -> None:
    user_id = user_id or message.from_user.id
    if await db.tokens_used_today(user_id) >= settings.daily_token_budget:
        await message.answer("You've hit today's usage limit — back tomorrow! 🌙")
        return
    await message.bot.send_chat_action(message.chat.id, "typing")
    try:
        reply = await agent.run_tutor_turn(user_id, project_id, text)
    except LLMError as e:
        await message.answer(
            "I'm a bit overloaded right now — try again in a minute. 🙏" if e.overloaded
            else "Something went wrong on my end. Your message wasn't lost — "
                 "just ask again.")
        return
    await rendering.send_long(message, reply,
                              reply_markup=_lesson_kb() if lesson_kb else None)


async def _begin_ingest(message: Message, url: str) -> None:
    user_id = message.from_user.id
    await db.get_or_create_user(user_id)
    try:
        url = cloner.validate_repo_url(url)
    except cloner.IngestError as e:
        await message.answer(str(e))
        return

    existing = await db.get_project_by_url(user_id, url)
    if existing:
        await message.answer(
            f"You already have <b>{existing.name}</b>. Refresh it?",
            parse_mode="HTML",
            reply_markup=_kb([("Refresh 🔄", f"refresh:{existing.id}")]))
        return

    name = cloner.repo_name_from_url(url)
    pid = await db.create_project(user_id, url, name)
    await db.set_active_project(user_id, pid)
    await message.answer("📖 Reading your project — this takes a minute or two…")
    _spawn_ingest(message, pid, user_id, url=url)


async def _begin_zip_ingest(message: Message, doc) -> None:
    user_id = message.from_user.id
    name = Path(doc.file_name).stem
    pid = await db.create_project(user_id, f"zip:{doc.file_name}", name)
    await db.set_active_project(user_id, pid)
    zip_path = files.ensure_project_dir(pid) / "upload.zip"
    await message.bot.download(doc, destination=zip_path)
    await message.answer("📦 Unpacking and reading your project…")
    _spawn_ingest(message, pid, user_id, zip_path=zip_path)


async def _save_doc(message: Message, doc, project_id: int) -> None:
    dest_dir = files.uploaded_docs_dir(project_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest_dir / doc.file_name
    await message.bot.download(doc, destination=tmp)
    text = await asyncio.to_thread(doc_collector.convert_to_text, tmp)
    (dest_dir / (Path(doc.file_name).stem + ".md")).write_text(text, encoding="utf-8")
    if tmp.suffix.lower() in {".pdf", ".docx"}:
        tmp.unlink(missing_ok=True)  # keep only the converted text


_bg_tasks: set[asyncio.Task] = set()  # keep refs so tasks aren't GC'd mid-run


def _spawn_ingest(message: Message, project_id: int, user_id: int, *,
                  url: str | None = None, zip_path: Path | None = None) -> None:
    """Fire-and-forget ingestion with a watchdog; notify on success/failure."""
    async def _run() -> None:
        try:
            result = await asyncio.wait_for(
                pipeline.run_ingestion(project_id, user_id, url=url, zip_path=zip_path),
                timeout=settings.ingest_watchdog_s)
        except asyncio.TimeoutError:
            await db.update_project(project_id, status="failed",
                                    fail_reason="took too long (timed out)")
            await message.answer("⏱ That took too long and I gave up. Try a smaller repo.")
            return
        except cloner.IngestError as e:
            await db.update_project(project_id, status="failed", fail_reason=str(e))
            await message.answer(f"❌ {e}")
            return
        except Exception as e:  # noqa: BLE001
            log.exception("ingestion crashed")
            await db.update_project(project_id, status="failed", fail_reason=str(e))
            await message.answer("❌ Something went wrong reading your project. Try again.")
            return

        await message.answer(
            f"✅ <b>{result['name']}</b> is ready.\n{result['description']}\n\n"
            f"📚 {result['lesson_count']} lessons: {result['course_title']}",
            parse_mode="HTML",
            reply_markup=_kb([("Start lesson 1 ▶️", "lesson:1"),
                              ("Ask me anything 💬", "ask")]))

    task = asyncio.create_task(_run())
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


@router.callback_query(F.data == "ask")
async def cb_ask(cb: CallbackQuery) -> None:
    await cb.answer()
    await cb.message.answer("Go ahead — ask me anything about your project. 💬")
