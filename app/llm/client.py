"""Thin Anthropic wrapper: retried calls, prompt caching, usage logging.

The tool-calling loop lives in core/tutor/agent.py; this module just does one
resilient `messages.create` and knows how to mark system blocks cacheable.
"""
from __future__ import annotations

import asyncio
import logging

from anthropic import AsyncAnthropic
from anthropic import APIConnectionError, APIStatusError, RateLimitError

from app.config import settings
from app.storage import db

log = logging.getLogger(__name__)

_client = AsyncAnthropic(api_key=settings.anthropic_api_key)

_RETRYABLE = (RateLimitError, APIConnectionError, APIStatusError)


def cached_system(static: str, dynamic: str = "") -> list[dict]:
    """System blocks with the cache breakpoint on the static prefix.

    Anthropic caches everything up to and including the block carrying
    cache_control. Put rules+brief+outline (identical every turn) in `static`
    and mark it; per-turn state goes in `dynamic` after it, uncached, so the
    stable prefix keeps hitting the cache.
    """
    blocks = [{"type": "text", "text": static, "cache_control": {"type": "ephemeral"}}]
    if dynamic:
        blocks.append({"type": "text", "text": dynamic})
    return blocks


async def complete(
    *,
    system: list[dict] | str,
    messages: list[dict],
    model: str,
    max_tokens: int = 4096,
    tools: list[dict] | None = None,
    user_id: int | None = None,
    project_id: int | None = None,
    retries: int = 2,
):
    """One messages.create with backoff retries. Returns the raw Message.

    Records token usage (input, output, and cache reads count as input) so the
    daily-budget check has data.
    """
    kwargs: dict = {"model": model, "max_tokens": max_tokens,
                    "system": system, "messages": messages}
    if tools:
        kwargs["tools"] = tools

    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            msg = await _client.messages.create(**kwargs)
            u = msg.usage
            in_tok = (u.input_tokens
                      + (getattr(u, "cache_read_input_tokens", 0) or 0)
                      + (getattr(u, "cache_creation_input_tokens", 0) or 0))
            await db.record_usage(user_id, project_id, model, in_tok, u.output_tokens)
            return msg
        except _RETRYABLE as e:
            last_err = e
            wait = 2 ** attempt
            log.warning("LLM call failed (attempt %d), retrying in %ds: %s",
                        attempt + 1, wait, e)
            await asyncio.sleep(wait)
    raise last_err  # exhausted retries


def text_of(msg) -> str:
    """Concatenate all text blocks of a Message."""
    return "".join(b.text for b in msg.content if b.type == "text").strip()
