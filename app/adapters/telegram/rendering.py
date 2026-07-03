"""Model markdown -> Telegram HTML, splitting, and the non-negotiable plain-text
fallback: a rejected-HTML 400 means the user gets NOTHING, so always retry raw."""
from __future__ import annotations

import html
import logging
import re

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message

log = logging.getLogger(__name__)

TG_LIMIT = 4096
CHUNK_BUDGET = 3500  # leave headroom for added HTML tags

_FENCE = re.compile(r"^```")


def _inline(text: str) -> str:
    """Apply inline formatting to already-HTML-escaped text."""
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<i>\1</i>", text)
    return text


def md_to_html(md: str) -> str:
    """Minimal, forgiving converter. Code fences -> <pre><code>, inline styles,
    headings -> bold. Everything is HTML-escaped first so stray < in samples is safe."""
    out, in_fence, buf = [], False, []
    for line in md.splitlines():
        if _FENCE.match(line):
            if in_fence:
                out.append("<pre><code>" + html.escape("\n".join(buf)) + "</code></pre>")
                buf = []
            in_fence = not in_fence
            continue
        if in_fence:
            buf.append(line)
            continue
        esc = html.escape(line)
        if re.match(r"#{1,6}\s", line):
            esc = "<b>" + re.sub(r"^#{1,6}\s+", "", esc) + "</b>"
        out.append(_inline(esc))
    if buf:  # unterminated fence
        out.append("<pre><code>" + html.escape("\n".join(buf)) + "</code></pre>")
    return "\n".join(out)


def _blocks(md: str) -> list[str]:
    """Split into atomic blocks: fenced code stays whole, paragraphs split on blanks."""
    blocks, cur, in_fence = [], [], False
    for line in md.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
            cur.append(line)
            continue
        if not line.strip() and not in_fence:
            if cur:
                blocks.append("\n".join(cur))
                cur = []
        else:
            cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def split_markdown(md: str, budget: int = CHUNK_BUDGET) -> list[str]:
    """Pack blocks into <=budget chunks, never splitting inside a code fence."""
    chunks, cur = [], ""
    for block in _blocks(md):
        if len(block) > budget:  # a single oversized block: hard-split it
            if cur:
                chunks.append(cur)
                cur = ""
            for i in range(0, len(block), budget):
                chunks.append(block[i:i + budget])
            continue
        if cur and len(cur) + len(block) + 2 > budget:
            chunks.append(cur)
            cur = block
        else:
            cur = f"{cur}\n\n{block}" if cur else block
    if cur:
        chunks.append(cur)
    return chunks or [""]


async def send_long(message: Message, raw_text: str, reply_markup=None) -> None:
    """Split, convert, send. On HTML parse rejection, resend the chunk as plain text."""
    chunks = split_markdown(raw_text)
    for i, chunk in enumerate(chunks):
        markup = reply_markup if i == len(chunks) - 1 else None
        try:
            await message.answer(md_to_html(chunk), parse_mode="HTML",
                                 reply_markup=markup)
        except TelegramBadRequest as e:
            log.warning("HTML send rejected, falling back to plain text: %s", e)
            await message.answer(chunk, parse_mode=None, reply_markup=markup)
