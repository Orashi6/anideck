from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from bot.middlewares import AntiAbuseMiddleware, AppContextMiddleware
from config import load_config
from database.pool import Database
from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from handlers import ALL_ROUTERS
from handlers.admin import _notify_settled_auctions
from services.battle import BattleManager
from services.card_renderer import CardRenderer
from services.gacha import GachaService
from utils.i18n import I18n


async def setup_bot_commands(bot: Bot) -> None:
    commands = [
        BotCommand(command="start", description="Botni boshlash / Запустить бота"),
        BotCommand(command="chests", description="Sandiqlar / Сундуки"),
        BotCommand(command="collection", description="Kolleksiya / Коллекция"),
        BotCommand(command="deck", description="Koloda / Колода"),
        BotCommand(command="arena", description="Arena / Арена"),
        BotCommand(command="tower", description="Cheksiz Minora / Башня"),
        BotCommand(command="expeditions", description="Ekspeditsiya / Экспедиция"),
        BotCommand(command="pass", description="Battle Pass"),
        BotCommand(command="trade", description="P2P Trade / Обмен"),
        BotCommand(command="auction", description="Auksion / Аукцион"),
        BotCommand(command="achievements", description="Yutuqlar / Достижения"),
        BotCommand(command="promo", description="Promo-kod / Промокод"),
        BotCommand(command="market", description="Bozor / Рынок"),
        BotCommand(command="shop", description="Doʻkon (Stars) / Магазин"),
        BotCommand(command="quests", description="Vazifalar / Задания"),
        BotCommand(command="leaderboard", description="Reyting / Рейтинг"),
        BotCommand(command="profile", description="Profil / Профиль"),
        BotCommand(command="settings", description="Sozlamalar / Настройки"),
        BotCommand(command="admin", description="Admin Panel"),
    ]
    await bot.set_my_commands(commands)


async def background_scheduler(bot: Bot, repo: Repository, p2repo: Phase2Repository, i18n: I18n) -> None:
    """Periodically settles expired auctions and triggers Sunday-end Tower TOP-10 payouts."""
    logger = logging.getLogger("scheduler")
    while True:
        try:
            settled = await p2repo.settle_expired_auctions()
            if settled:
                await _notify_settled_auctions(bot, settled, repo, i18n)
                logger.info("Auto-settled %s expired auction(s)", len(settled))

            now = datetime.now(timezone.utc)
            if now.weekday() == 6 and now.hour >= 23:
                paid = await p2repo.payout_tower_weekly()
                if paid:
                    logger.info("Paid weekly Tower TOP-10 rewards to %s player(s)", len(paid))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Background scheduler tick error: %s", exc)
        await asyncio.sleep(60)


async def start_health_server() -> web.AppRunner | None:
    """Starts a minimal HTTP health-check server when PORT is set (e.g. Render Web Service)."""
    raw_port = os.getenv("PORT", "").strip()
    if not raw_port:
        return None
    port = int(raw_port)

    async def handle_health(_request: web.Request) -> web.Response:
        return web.Response(text="OK")

    app = web.Application()
    app.router.add_get("/", handle_health)
    app.router.add_get("/health", handle_health)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    logging.getLogger("health").info("Health-check HTTP server listening on 0.0.0.0:%s", port)
    return runner


async def main() -> None:
    config = load_config()
    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    logger = logging.getLogger(__name__)

    db = Database(config.database_url)
    await db.connect()
    await db.init_schema(config.schema_path)
    await db.run_migrations(config.migrations_dir)

    repo = Repository(db.pool)
    p2repo = Phase2Repository(repo)
    i18n = I18n(config.locales_dir)
    renderer = CardRenderer(cache_dir=config.cards_cache_dir, fonts_dir=config.fonts_dir)
    gacha = GachaService(repo)
    battle_manager = BattleManager()

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    dp.workflow_data.update(
        {
            "config": config,
            "db": db,
            "repo": repo,
            "p2repo": p2repo,
            "i18n": i18n,
            "renderer": renderer,
            "gacha": gacha,
            "battle_manager": battle_manager,
        }
    )

    context_mw = AppContextMiddleware(repo=repo, i18n=i18n, config=config)
    anti_abuse_mw = AntiAbuseMiddleware(i18n=i18n, min_callback_interval=0.25)
    dp.message.middleware(context_mw)
    dp.callback_query.middleware(context_mw)
    dp.callback_query.middleware(anti_abuse_mw)
    dp.pre_checkout_query.middleware(context_mw)

    for router in ALL_ROUTERS:
        dp.include_router(router)

    await setup_bot_commands(bot)
    health_runner = await start_health_server()
    scheduler_task = asyncio.create_task(background_scheduler(bot, repo, p2repo, i18n))
    logger.info("Starting Anime Card RPG bot (Phase 2)...")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass
        if health_runner is not None:
            await health_runner.cleanup()
        await renderer.close()
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
