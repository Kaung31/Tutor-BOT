"""Thin Anthropic wrapper: retried calls, prompt caching, usage logging.

The tool-calling loop lives in core/tutor/agent.py; this module just does one
resilient `messages.create`, knows how to mark system blocks cacheable, and
surfaces overload distinctly so the adapter can say "try again in a minute".
"""
from __future__ import annotations

import asyncio
import logging
import random

from anthropic import (AsyncAnthropic, APIConnectionError, APIStatusError,
                       APITimeoutError, RateLimitError)

from app.config import settings
from app.storage import db

log = logging.getLogger(__name__)

# max_retries=0: our loop below is the single source of retry/backoff truth (§9),
# otherwise the SDK's default 2 retries compound with ours.
_client = AsyncAnthropic(api_key=settings.anthropic_api_key, max_retries=0)

_RETRYABLE = (RateLimitError, APIConnectionError, APITimeoutError, APIStatusError)


class LLMError(Exception):
    """Raised after retries are exhausted. `overloaded` picks the user message."""

    def __init__(self, overloaded: bool = False):
        self.overloaded = overloaded
        super().__init__("overloaded" if overloaded else "llm call failed")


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


def _status(e: Exception) -> int | None:
    return getattr(e, "status_code", None)


def _is_overload(e: Exception) -> bool:
    return isinstance(e, RateLimitError) or _status(e) in (429, 529)


def _is_5xx(e: Exception) -> bool:
    sc = _status(e)
    return sc is not None and 500 <= sc < 600


async def complete(
    *,
    system: list[dict] | str,
    messages: list[dict],
    model: str,
    max_tokens: int,
    temperature: float | None = None,
    timeout: float | None = None,
    tools: list[dict] | None = None,
    user_id: int | None = None,
    project_id: int | None = None,
    retries: int | None = None,
):
    """One messages.create with backoff retries. Returns the raw Message.

    Backoff (guide §9): 5xx retries immediately once then backs off; 429/overload
    backs off exponentially with jitter (1s -> 2s -> 4s). Records token usage
    (cache reads count as input) so the daily-budget check has data.
    """
    retries = settings.llm_retries if retries is None else retries
    kwargs: dict = {"model": model, "max_tokens": max_tokens,
                    "system": system, "messages": messages}
    if temperature is not None:  # some models (Opus 4.8) reject the param entirely
        kwargs["temperature"] = temperature
    if timeout is not None:
        kwargs["timeout"] = timeout
    if tools:
        kwargs["tools"] = tools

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
            # APIStatusError also covers 4xx (bad request, auth) — those aren't
            # transient, so don't waste retries/money; fail fast.
            transient = (isinstance(e, (RateLimitError, APIConnectionError,
                                        APITimeoutError))
                         or _is_5xx(e) or _is_overload(e))
            if not transient:
                log.error("LLM call non-retryable error: %s", e)
                raise LLMError(overloaded=False) from e
            if attempt == retries:
                log.error("LLM call failed after %d attempts: %s", attempt + 1, e)
                raise LLMError(overloaded=_is_overload(e)) from e
            if _is_5xx(e) and attempt == 0:
                wait = 0.0  # 5xx: one immediate retry
            else:
                base = 2 ** attempt
                wait = base + random.uniform(0, base * 0.5)  # jittered backoff
            log.warning("LLM call failed (attempt %d), retrying in %.1fs: %s",
                        attempt + 1, wait, e)
            await asyncio.sleep(wait)


def text_of(msg) -> str:
    """Concatenate all text blocks of a Message."""
    return "".join(b.text for b in msg.content if b.type == "text").strip()
