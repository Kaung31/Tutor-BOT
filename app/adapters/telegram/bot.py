from aiogram import Bot, Dispatcher

from app.adapters.telegram.handlers import router
from app.config import settings


def build() -> tuple[Bot, Dispatcher]:
    bot = Bot(settings.bot_token)  # default parse_mode=None; HTML set per-message
    dp = Dispatcher()
    dp.include_router(router)
    return bot, dp
