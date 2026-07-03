"""Orchestrates one ingestion: clone/zip -> filter -> docs -> analyst -> commit.
Runs as a background task. Sets project status and returns a summary for the user."""
from __future__ import annotations

import asyncio
import logging
import shutil
from pathlib import Path

from app.core.ingestion import analyst, cloner, doc_collector, filters
from app.storage import db, files

log = logging.getLogger(__name__)


def _copy_uploaded_docs(project_id: int, repo: Path) -> list[tuple[str, int]]:
    """Copy sibling _uploaded_docs into repo/_uploaded_docs so tools/analyst see
    them via the normal path. Returns their (rel_path, size) for the file list."""
    src = files.uploaded_docs_dir(project_id)
    if not src.exists():
        return []
    dest = repo / "_uploaded_docs"
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for f in src.iterdir():
        if f.is_file():
            shutil.copy2(f, dest / f.name)
            out.append((f"_uploaded_docs/{f.name}", f.stat().st_size))
    return out


async def _sync_lessons(project_id: int, user_id: int, lessons: list[dict]) -> None:
    """Replace lessons; carry progress forward for titles that survived a refresh."""
    old_lessons = await db.get_lessons(project_id)
    old_progress = await db.get_progress(user_id, project_id)  # {lesson_id: status}
    status_by_title = {l.title: old_progress.get(l.id) for l in old_lessons}

    await db.replace_lessons(project_id, lessons)

    for nl in await db.get_lessons(project_id):
        st = status_by_title.get(nl.title)
        if st:
            await db.set_progress(user_id, project_id, nl.id, st)


def _one_line_description(brief: str) -> str:
    """First real line under '## What this project is'."""
    lines = brief.splitlines()
    for i, line in enumerate(lines):
        if line.strip().lower().startswith("## what this project is"):
            for nxt in lines[i + 1:]:
                if nxt.strip():
                    return nxt.strip()
    return "Your project is ready."


async def run_ingestion(project_id: int, user_id: int, *,
                        url: str | None = None, zip_path: Path | None = None) -> dict:
    """Raises on failure (caller records status=failed + fail_reason)."""
    await db.update_project(project_id, status="ingesting")
    files.ensure_project_dir(project_id)
    repo = files.reset_repo(project_id)
    project = await db.get_project(project_id)

    if url:
        head_sha = await asyncio.to_thread(cloner.clone_repo, url, repo)
        file_list = await asyncio.to_thread(cloner.tracked_files, repo)
        name = cloner.repo_name_from_url(url)
    else:
        repo.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(cloner.extract_zip, zip_path, repo)
        head_sha = None
        file_list = cloner.walk_files(repo)
        name = project.name

    file_list += _copy_uploaded_docs(project_id, repo)

    manifest = filters.filter_files(file_list)
    manifest["head_sha"] = head_sha
    files.write_manifest(project_id, manifest)
    files.prune_repo(project_id, {f["path"] for f in manifest["kept"]})

    doc_paths = [f["path"] for f in manifest["kept"] if f["kind"] == "doc"]
    docs = doc_collector.collect(repo, doc_paths)
    input_text = analyst.build_input(docs, manifest["kept"], repo)

    brief = await analyst.generate_brief(name, input_text, project_id, user_id)
    files.write_brief(project_id, brief)

    valid_paths = {f["path"] for f in manifest["kept"]}
    outline = await analyst.generate_outline(
        name, input_text, brief, valid_paths, project_id, user_id)
    files.write_outline(project_id, outline)

    lessons = outline["lessons"]
    await _sync_lessons(project_id, user_id, lessons)

    await db.update_project(project_id, status="ready", name=name)
    log.info("ingestion complete: project=%d lessons=%d", project_id, len(lessons))
    return {
        "name": name,
        "description": _one_line_description(brief),
        "lesson_count": len(lessons),
        "course_title": outline.get("course_title", f"Understanding {name}"),
    }
