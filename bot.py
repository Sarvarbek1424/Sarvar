from __future__ import annotations

import asyncio
import logging
import os
from typing import Optional

from aiohttp import web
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


async def start_health_server(port: int) -> web.AppRunner:
    """Lightweight HTTP server for Render health checks and keep-alive pings."""

    async def handle_health(_request: web.Request) -> web.Response:
        return web.Response(text="QuizBot Pro is running!")

    app = web.Application()
    app.router.add_get("/", handle_health)
    app.router.add_get("/health", handle_health)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    logging.info("Health-check server listening on port %s", port)
    return runner


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    config = load_config()
    db = Database(config.db_path, config.database_url)
    await db.connect()

    health_runner: Optional[web.AppRunner] = None
    port_raw = os.getenv("PORT", "").strip()
    if port_raw.isdigit():
        health_runner = await start_health_server(int(port_raw))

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
        if health_runner is not None:
            await health_runner.cleanup()
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
