"""Entrypoint: init DB, start long-polling."""
import asyncio
import logging

from app.adapters.telegram.bot import build
from app.storage import db


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    await db.init_db()
    bot, dp = build()
    try:
        await dp.start_polling(bot)
    finally:
        await db.close_db()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
