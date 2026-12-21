from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, PreCheckoutQuery, TelegramObject

from config import Config
from database.repositories import Repository
from utils.i18n import I18n


class AntiAbuseMiddleware(BaseMiddleware):
    """
    Protects against button spam and concurrent double-spend clicks:
      - Per-user callback rate limit (default 0.55s)
      - Per-user asyncio.Lock serializing state-changing callback queries
    """

    def __init__(self, i18n: I18n, min_callback_interval: float = 0.55) -> None:
        self.i18n = i18n
        self.min_interval = min_callback_interval
        self._last_click: Dict[int, float] = {}
        self._locks: Dict[int, asyncio.Lock] = {}

    def _get_lock(self, user_id: int) -> asyncio.Lock:
        lock = self._locks.get(user_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[user_id] = lock
        return lock

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")
        if tg_user is None or getattr(tg_user, "is_bot", False):
            return await handler(event, data)

        uid = tg_user.id
        if isinstance(event, CallbackQuery):
            now = time.monotonic()
            last = self._last_click.get(uid, 0.0)
            lang = data.get("lang", "uz")
            if now - last < self.min_interval:
                await event.answer(self.i18n.t("common.rate_limited", lang), show_alert=False)
                return None
            self._last_click[uid] = now

            lock = self._get_lock(uid)
            if lock.locked():
                await event.answer(self.i18n.t("common.busy_action", lang), show_alert=False)
                return None
            async with lock:
                return await handler(event, data)

        return await handler(event, data)


class AppContextMiddleware(BaseMiddleware):
    """Loads user profile, language, global settings, enforces bans & maintenance mode."""

    def __init__(self, repo: Repository, i18n: I18n, config: Config) -> None:
        self.repo = repo
        self.i18n = i18n
        self.config = config

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")
        if tg_user is None or getattr(tg_user, "is_bot", False):
            return await handler(event, data)

        is_admin = tg_user.id in self.config.admin_ids
        settings = await self.repo.get_all_settings()

        default_lang = "ru" if (tg_user.language_code or "").startswith("ru") else "uz"
        user, is_new = await self.repo.get_or_create_user(
            user_id=tg_user.id,
            username=tg_user.username,
            first_name=tg_user.first_name or "Player",
            default_lang=default_lang,
        )
        lang = user["language"] if user["language"] in ("uz", "ru") else "uz"

        data["user"] = user
        data["is_new_user"] = is_new
        data["lang"] = lang
        data["is_admin"] = is_admin
        data["settings"] = settings

        if isinstance(event, PreCheckoutQuery):
            return await handler(event, data)

        if user["is_banned"] and not is_admin:
            text = self.i18n.t("common.banned", lang, reason=user["ban_reason"] or "Rule violation")
            if isinstance(event, Message):
                await event.answer(text)
            elif isinstance(event, CallbackQuery):
                await event.answer(text, show_alert=True)
            return None

        if bool(settings.get("maintenance_mode", False)) and not is_admin:
            text = self.i18n.t("common.maintenance", lang)
            if isinstance(event, Message):
                await event.answer(text)
            elif isinstance(event, CallbackQuery):
                await event.answer(text, show_alert=True)
            return None

        return await handler(event, data)
