"""The strong-model pass. Two calls (simpler + more reliable than one sentinel-split
response): brief.md, then a validated outline.json. This is the product's core asset."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from app.config import settings
from app.llm import client

log = logging.getLogger(__name__)

# ~125K tokens of code, leaving room for docs + system + output in a 200K window.
# ponytail: single-call with a char cap; add map-reduce when a repo blows this.
CODE_INPUT_CHAR_CAP = 500_000

ANALYST_SYSTEM = """\
You are a senior engineer analyzing a codebase built by a beginner using AI \
coding tools ("vibe coding"). Your output will be the permanent knowledge base \
a tutor uses to teach this person their own project.

Rules:
- Only state facts you can ground in the provided files. When you infer something \
(e.g. why a library was likely chosen), label it as inference.
- Where documentation and code disagree, say so explicitly.
- Write for the tutor, not the user: dense, precise, path-heavy.
- Every file in the file tree must appear in the file map, even if the line is \
just "config file for X".
- Plain language over jargon in the "What this project is" section; precise \
technical language everywhere else."""

BRIEF_INSTRUCTION = """\
Produce brief.md (target 3,000-5,000 tokens) with exactly these sections:

# Project brief: {name}

## What this project is
2-3 sentences, plain language.

## Architecture
How the pieces fit. Request/data flow in prose.

## Stack inventory
Each language/framework/library actually used, with WHERE (file paths) and, if \
the docs state it, WHY. If not documented, say "reason not documented".

## File map
Every analyzed file: path — one line on what it does and what depends on it.

## Doc-to-code links
Claims in the docs mapped to the files that implement them.

## Notable patterns and gotchas
Unusual patterns, TODOs, dead code, security-relevant spots, and any places \
where docs and code disagree (flag these explicitly).

Output only the markdown, no preamble."""

OUTLINE_INSTRUCTION = """\
Now produce the course outline as JSON only (no prose, no code fences).
Aim for 4-8 lessons ordered pedagogically: big picture -> data flow -> each \
major subsystem -> cross-cutting concerns (auth, errors, deployment).
Every file_ref must be a path that exists in the file tree above.

Schema:
{{
  "course_title": "Understanding your <Name>",
  "lessons": [
    {{"ordinal": 1, "title": "...", "objectives": ["...", "..."], "file_refs": ["path"]}}
  ]
}}"""


def build_input(docs: list[tuple[str, str]], kept: list[dict], repo_path: Path) -> str:
    parts = ["=== DOCS ===\n"]
    for path, text in docs:
        parts.append(f"\n--- {path} ---\n{text}\n")

    parts.append("\n=== FILE TREE ===\n")
    for f in kept:
        tag = "" if f["analyzed"] else "  [listed, not analyzed]"
        parts.append(f"{f['path']} ({f['language']}){tag}\n")

    parts.append("\n=== CODE ===\n")
    budget = CODE_INPUT_CHAR_CAP
    doc_paths = {p for p, _ in docs}
    for f in kept:
        if f["kind"] != "code" or not f["analyzed"] or f["path"] in doc_paths:
            continue
        try:
            text = (repo_path / f["path"]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if budget - len(text) < 0:
            break
        budget -= len(text)
        parts.append(f"\n--- {f['path']} ---\n{text}\n")
    return "".join(parts)


async def generate_brief(name: str, input_text: str, project_id: int, user_id: int) -> str:
    msg = await client.complete(
        system=ANALYST_SYSTEM,
        messages=[{"role": "user", "content":
                   input_text + "\n\n" + BRIEF_INSTRUCTION.format(name=name)}],
        model=settings.analyst_model, max_tokens=settings.brief_max_tokens,
        temperature=settings.analyst_temperature, timeout=settings.brief_timeout_s,
        user_id=user_id, project_id=project_id,
    )
    return client.text_of(msg)


def validate_outline(outline: dict, valid_paths: set[str]) -> list[str]:
    errors = []
    lessons = outline.get("lessons")
    if not isinstance(lessons, list) or not lessons:
        return ["'lessons' must be a non-empty array"]
    for i, les in enumerate(lessons):
        for key in ("ordinal", "title", "objectives", "file_refs"):
            if key not in les:
                errors.append(f"lesson {i}: missing '{key}'")
        for ref in les.get("file_refs", []):
            if ref not in valid_paths:
                errors.append(f"lesson {i}: file_ref '{ref}' not in file tree")
    return errors


async def generate_outline(name: str, input_text: str, brief: str,
                           valid_paths: set[str], project_id: int, user_id: int) -> dict:
    prompt = (input_text + "\n\n=== BRIEF ===\n" + brief + "\n\n"
              + OUTLINE_INSTRUCTION.format())
    for attempt in range(2):
        msg = await client.complete(
            system=ANALYST_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            model=settings.analyst_model, max_tokens=settings.outline_max_tokens,
            temperature=settings.analyst_temperature, timeout=settings.outline_timeout_s,
            user_id=user_id, project_id=project_id,
        )
        raw = client.text_of(msg)
        try:
            outline = json.loads(_strip_fences(raw))
            errors = validate_outline(outline, valid_paths)
            if not errors:
                return outline
        except json.JSONDecodeError as e:
            errors = [f"invalid JSON: {e}"]
        log.warning("outline validation failed (attempt %d): %s", attempt + 1, errors)
        prompt += ("\n\nYour previous output had these problems, fix them and "
                   "return only valid JSON:\n" + "\n".join(errors))
    raise ValueError("analyst produced invalid course outline after retry")


def _strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        text = text.rsplit("```", 1)[0]
    return text.strip()
