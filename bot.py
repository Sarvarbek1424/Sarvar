from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from config import load_config
from database import Database
from handlers import common, file_upload, my_quizzes, quiz_create, quiz_runner


async def set_commands(bot: Bot) -> None:
    commands = [
        BotCommand(command="start", description="Bosh menyu"),
        BotCommand(command="newquiz", description="Yangi test yaratish (@QuizBot uslubida)"),
        BotCommand(command="quizzes", description="Mening testlarim"),
        BotCommand(command="done", description="Savol qo'shishni yakunlash"),
        BotCommand(command="stop", description="Faol testni to'xtatish va reyting"),
        BotCommand(command="cancel", description="Joriy amalni bekor qilish"),
        BotCommand(command="help", description="Qo'llanma va formatlar"),
    ]
    await bot.set_my_commands(commands)


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    config = load_config()
    db = Database(config.db_path)
    await db.connect()

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    # Inject shared dependencies into every handler
    dp["db"] = db
    dp["config"] = config

    # Router registration order matters!
    dp.include_router(common.router)
    dp.include_router(quiz_create.router)
    dp.include_router(file_upload.router)
    dp.include_router(my_quizzes.router)
    dp.include_router(quiz_runner.router)

    await set_commands(bot)
    logging.info("QuizBot Pro ishga tushdi!")
    try:
        await dp.start_polling(
            bot,
            allowed_updates=[
                "message",
                "callback_query",
                "poll",
                "poll_answer",
                "inline_query",
            ],
        )
    finally:
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
