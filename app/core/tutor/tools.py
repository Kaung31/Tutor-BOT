"""Tutor tools: boring and safe by construction. Path-guarded reads, capped search,
and — critically — every truncation is announced so the model never teaches from
half a file it thinks it saw whole."""
from __future__ import annotations

import asyncio
import re
from asyncio.subprocess import PIPE
from pathlib import Path

from app.storage import db, files

MAX_FILE_LINES = 400
MAX_SEARCH_MATCHES = 50
SEARCH_TIMEOUT_S = 10

TOOLS = [
    {
        "name": "get_file",
        "description": "Read a file from the user's project. Use when you need actual "
                       "code, not just the file's purpose (that's in the brief).",
        "input_schema": {"type": "object", "properties": {
            "path": {"type": "string"},
            "start_line": {"type": "integer"},
            "end_line": {"type": "integer"}}, "required": ["path"]},
    },
    {
        "name": "search_code",
        "description": "Regex/keyword search across all project files. Returns matching "
                       "lines with paths and line numbers. Use to find where something "
                       "is defined or used.",
        "input_schema": {"type": "object",
                         "properties": {"pattern": {"type": "string"}},
                         "required": ["pattern"]},
    },
    {
        "name": "list_files",
        "description": "List files, optionally under a subdirectory.",
        "input_schema": {"type": "object",
                         "properties": {"subdir": {"type": "string"}}},
    },
    {
        "name": "get_lesson",
        "description": "Fetch full details of a lesson by ordinal.",
        "input_schema": {"type": "object",
                         "properties": {"ordinal": {"type": "integer"}},
                         "required": ["ordinal"]},
    },
    {
        "name": "update_progress",
        "description": "Mark a lesson in_progress or done for this user.",
        "input_schema": {"type": "object", "properties": {
            "ordinal": {"type": "integer"},
            "status": {"type": "string", "enum": ["in_progress", "done"]}},
            "required": ["ordinal", "status"]},
    },
]


async def get_file(project_id: int, user_id: int, path: str,
                   start_line: int | None = None, end_line: int | None = None) -> str:
    try:
        target = files.resolve_in_repo(project_id, path)
    except ValueError:
        return f"Refused: '{path}' is outside the project."
    if not target.is_file():
        return f"No file at '{path}'. Use list_files to see what exists."
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        return f"Couldn't read '{path}': {e}"

    total = len(lines)
    start = max(0, (start_line - 1) if start_line else 0)
    end = end_line if end_line else total
    window = lines[start:end]

    truncated = len(window) > MAX_FILE_LINES
    if truncated:
        window = window[:MAX_FILE_LINES]
    body = "\n".join(f"{start + i + 1}\t{ln}" for i, ln in enumerate(window))
    out = f"{path} (lines {start + 1}-{start + len(window)} of {total}):\n{body}"
    if truncated:
        nxt = start + MAX_FILE_LINES + 1
        out += (f"\n[truncated: showing lines {start + 1}-{start + MAX_FILE_LINES} "
                f"of {total} — call again with start_line={nxt}]")
    return out


async def search_code(project_id: int, user_id: int, pattern: str) -> str:
    root = files.repo_dir(project_id)
    lines: list[str]
    try:
        proc = await asyncio.create_subprocess_exec(
            "rg", "--line-number", "--no-heading", "--color=never",
            "--max-columns", "300", "-e", pattern, ".",
            cwd=str(root), stdout=PIPE, stderr=PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), SEARCH_TIMEOUT_S)
        if proc.returncode == 2:  # rg error (usually bad regex)
            return f"Search error: {err.decode('utf-8', 'replace').strip()}"
        lines = out.decode("utf-8", "replace").splitlines()
    except FileNotFoundError:
        lines = _py_search(root, pattern)  # ripgrep not installed
    except asyncio.TimeoutError:
        return "Search timed out — narrow the pattern."
    except re.error as e:
        return f"Bad regex: {e}"

    if not lines:
        return f"No matches for /{pattern}/."
    capped = lines[:MAX_SEARCH_MATCHES]
    result = "\n".join(capped)
    if len(lines) > MAX_SEARCH_MATCHES:
        result += "\n[more matches exist — narrow the pattern]"
    return result


def _py_search(root: Path, pattern: str) -> list[str]:
    """Pure-Python fallback when ripgrep is absent."""
    rx = re.compile(pattern)  # may raise re.error, handled by caller
    hits = []
    for f in root.rglob("*"):
        if not f.is_file():
            continue
        try:
            for n, line in enumerate(f.read_text("utf-8", "replace").splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{f.relative_to(root)}:{n}:{line.strip()[:300]}")
                    if len(hits) > MAX_SEARCH_MATCHES:
                        return hits
        except OSError:
            continue
    return hits


async def list_files(project_id: int, user_id: int, subdir: str | None = None) -> str:
    manifest = files.read_manifest(project_id)
    paths = [f["path"] for f in manifest.get("kept", [])]
    if subdir:
        prefix = subdir.strip("/") + "/"
        paths = [p for p in paths if p.startswith(prefix)]
    if not paths:
        return "No files found." + (f" under '{subdir}'." if subdir else "")
    return "\n".join(sorted(paths))


async def get_lesson(project_id: int, user_id: int, ordinal: int) -> str:
    lesson = await db.get_lesson(project_id, ordinal)
    if not lesson:
        return f"No lesson {ordinal}."
    objectives = "\n".join(f"- {o}" for o in lesson.objectives)
    return (f"Lesson {lesson.ordinal}: {lesson.title}\n"
            f"Objectives:\n{objectives}\n"
            f"Relevant files: {', '.join(lesson.file_refs)}")


async def update_progress(project_id: int, user_id: int, ordinal: int, status: str) -> str:
    lesson = await db.get_lesson(project_id, ordinal)
    if not lesson:
        return f"No lesson {ordinal} to update."
    await db.set_progress(user_id, project_id, lesson.id, status)
    return f"Lesson {ordinal} marked {status}."


DISPATCH = {
    "get_file": get_file, "search_code": search_code, "list_files": list_files,
    "get_lesson": get_lesson, "update_progress": update_progress,
}
