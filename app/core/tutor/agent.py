"""The tutor: one tool-calling loop, one agent for both Q&A and lessons.

Per-user serialization (double-texting races history and doubles the bill) and
persist-final-text-only (raw tool rounds break API pairing and bloat context)."""
from __future__ import annotations

import logging
from collections import defaultdict
from asyncio import Lock

from app.config import settings
from app.core.tutor import prompts, tools
from app.llm import client
from app.storage import db, files

log = logging.getLogger(__name__)

MAX_TOOL_ITERATIONS = 8
HISTORY_TURNS = 20

_locks: dict[int, Lock] = defaultdict(Lock)  # ponytail: one process; per-account


def _active_ordinal(lessons, progress: dict[int, str]) -> int | None:
    ords = [l.ordinal for l in lessons if progress.get(l.id) == "in_progress"]
    return max(ords) if ords else None


async def run_tutor_turn(user_id: int, project_id: int, user_message: str) -> str:
    """Serialized per user. Returns the final assistant text."""
    async with _locks[user_id]:
        return await _turn(user_id, project_id, user_message)


async def _turn(user_id: int, project_id: int, user_message: str) -> str:
    brief = files.read_brief(project_id)
    lessons = await db.get_lessons(project_id)
    progress = await db.get_progress(user_id, project_id)
    static, dynamic = prompts.build_system(
        brief, lessons, progress, _active_ordinal(lessons, progress))
    system = client.cached_system(static, dynamic)

    history = await db.recent_messages(user_id, project_id, HISTORY_TURNS)
    messages = [{"role": m["role"], "content": m["content"]} for m in history]
    messages.append({"role": "user", "content": user_message})

    final_text = ""
    for _ in range(MAX_TOOL_ITERATIONS):
        msg = await client.complete(
            system=system, messages=messages, model=settings.tutor_model,
            max_tokens=2000, tools=tools.TOOLS,
            user_id=user_id, project_id=project_id)

        if msg.stop_reason != "tool_use":
            final_text = client.text_of(msg)
            break

        # append the assistant's tool_use turn, then run the tools
        messages.append({"role": "assistant", "content": msg.content})
        results = []
        for block in msg.content:
            if block.type != "tool_use":
                continue
            fn = tools.DISPATCH.get(block.name)
            try:
                out = (await fn(project_id, user_id, **block.input)
                       if fn else f"Unknown tool {block.name}")
            except Exception as e:  # noqa: BLE001 — tool errors go back to the model
                log.exception("tool %s failed", block.name)
                out = f"Tool error: {e}"
            log.info("tool %s -> %d chars", block.name, len(out))
            results.append({"type": "tool_result", "tool_use_id": block.id,
                            "content": out})
        messages.append({"role": "user", "content": results})
    else:
        final_text = (final_text
                      or "I dug through a few files but ran out of steps — "
                         "ask me to narrow in and I'll continue.")

    if not final_text:
        final_text = "…(no reply generated, try again)"

    # persist ONLY the user message and the final reply
    await db.add_message(user_id, project_id, "user", user_message)
    await db.add_message(user_id, project_id, "assistant", final_text)
    return final_text
