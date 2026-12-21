from __future__ import annotations

from typing import Any, Dict

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from database.repositories_phase2 import Phase2Repository
from utils.formatting import escape_html
from utils.i18n import I18n

router = Router(name="promo")


@router.message(Command("promo"))
async def cmd_promo(
    message: Message,
    command: CommandObject,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("promo_enabled", True)):
        await message.answer(i18n.t("common.feature_disabled", lang))
        return
    code = (command.args or "").strip()
    if not code:
        await message.answer(i18n.t("promo.usage", lang))
        return
    status, res = await p2repo.redeem_promo(user["id"], code)
    if status == "ok" and res:
        card_part = i18n.t("promo.card_part", lang, name=escape_html(res["card"]["name"])) if res.get("card") else ""
        await message.answer(
            i18n.t(
                "promo.ok",
                lang,
                code=res["code"],
                coins=res["coins"],
                gems=res["gems"],
                spins=res["spins"],
                card_part=card_part,
            )
        )
        return
    key_map = {
        "not_found": "promo.not_found",
        "expired": "promo.expired",
        "exhausted": "promo.exhausted",
        "already_used": "promo.already_used",
    }
    await message.answer(i18n.t(key_map.get(status, "promo.not_found"), lang))
