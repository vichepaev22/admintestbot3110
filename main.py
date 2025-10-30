"""Entry point for the Telegram membership bot.

This script initialises the database, creates the Telegram
application, registers handlers, restores scheduled tasks and starts
the bot using long‑polling.  It can optionally expose a FastAPI
endpoint for webhooks (see `create_app`).
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Optional

from fastapi import FastAPI, Request
from telegram.ext import Application

from .app.config import settings
from .app.database import init_db
from .app.handlers import BotHandlers
from .app.scheduler import MembershipScheduler


logging.basicConfig(
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


async def run_bot() -> None:
    """Initialise and run the bot using long‑polling."""
    init_db()
    # Create Telegram application
    application = Application.builder().token(settings.telegram_token).build()
    # Store owner_id in bot_data for scheduler notifications
    application.bot_data["owner_id"] = settings.owner_id
    # Create scheduler and handlers
    scheduler = MembershipScheduler(application)
    handlers = BotHandlers(application, scheduler)
    handlers.register_handlers()
    # Start scheduler and restore jobs
    await scheduler.start()
    await scheduler.restore_jobs()
    logger.info("Bot is starting via polling...")
    await application.run_polling()


def create_app() -> FastAPI:
    """Create a FastAPI app that proxies webhook updates to PTB.

    This function is optional and allows running the bot under a web
    server.  Use environment variables `WEBHOOK_PATH` and
    `WEBHOOK_SECRET` to configure the endpoint.  Note that you must
    separately call `application.bot.set_webhook` with the public URL
    pointing to this path (not handled here).
    """
    init_db()
    application = Application.builder().token(settings.telegram_token).build()
    application.bot_data["owner_id"] = settings.owner_id
    scheduler = MembershipScheduler(application)
    handlers = BotHandlers(application, scheduler)
    handlers.register_handlers()
    # Create FastAPI app
    fastapi_app = FastAPI()

    @fastapi_app.on_event("startup")
    async def startup_event() -> None:
        await scheduler.start()
        await scheduler.restore_jobs()
        # Do not call run_polling when using webhook
        logger.info("FastAPI startup complete")

    webhook_path = os.getenv("WEBHOOK_PATH", "/tg/webhook")

    @fastapi_app.post(webhook_path)
    async def webhook(request: Request) -> dict[str, str]:
        update = await request.json()
        await application.update_queue.put(update)
        return {"status": "ok"}

    return fastapi_app


if __name__ == "__main__":
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user")