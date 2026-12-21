from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from config import BP_XP_SOURCES
from bot.keyboards import quests_kb
from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from services.quests import DAILY_QUEST_DEFS
from utils.i18n import I18n

router = Router(name="quests")


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _build_quests_view(user_id: int, lang: str, repo: Repository, i18n: I18n) -> tuple[str, Any]:
    fresh = await repo.get_user(user_id)
    quests = await repo.ensure_daily_quests(user_id, DAILY_QUEST_DEFS)
    today = datetime.now(timezone.utc).date()
    streak_ready = fresh["last_streak_claim"] != today
    streak_status = i18n.t("quests.streak_ready" if streak_ready else "quests.streak_claimed", lang)

    lines = []
    for q in quests:
        if q["claimed"]:
            icon = "✅"
        elif q["progress"] >= q["target"]:
            icon = "🎁"
        else:
            icon = "▫️"
        title = i18n.t(f"quests.q_{q['quest_code']}", lang)
        gems_part = f"+ {q['reward_gems']} 💎" if q["reward_gems"] > 0 else ""
        lines.append(
            i18n.t(
                "quests.quest_line",
                lang,
                icon=icon,
                title=title,
                progress=q["progress"],
                target=q["target"],
                coins=q["reward_coins"],
                gems_part=gems_part,
            )
        )

    text = i18n.t(
        "quests.title",
        lang,
        streak=fresh["streak_count"],
        streak_status=streak_status,
        quests_text="\n".join(lines),
    )
    return text, quests_kb(i18n, lang, quests, streak_ready)


@router.message(Command("quests"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.quests"))
async def cmd_quests(message: Message, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    text, kb = await _build_quests_view(user["id"], lang, repo, i18n)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "quest:menu")
async def cb_quests_menu(call: CallbackQuery, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    await call.answer()
    text, kb = await _build_quests_view(user["id"], lang, repo, i18n)
    await call.message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "quest:streak")
async def cb_claim_streak(call: CallbackQuery, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    claimed, day, coins, gems = await repo.claim_daily_streak(user["id"])
    if not claimed:
        await call.answer(i18n.t("quests.streak_already", lang), show_alert=True)
        return
    await call.answer(f"+{coins} 💰 +{gems} 💎", show_alert=True)
    await call.message.answer(i18n.t("quests.streak_ok", lang, day=day, coins=coins, gems=gems))
    text, kb = await _build_quests_view(user["id"], lang, repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("quest:claim:"))
async def cb_claim_quest(call: CallbackQuery, user: Any, lang: str, repo: Repository, p2repo: Phase2Repository, i18n: I18n) -> None:
    code = call.data.split(":")[2]
    status, coins, gems = await repo.claim_quest(user["id"], code)
    if status != "ok":
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    await p2repo.add_bp_xp(user["id"], BP_XP_SOURCES["quest_claim"])
    await call.answer(i18n.t("quests.quest_ok", lang, coins=coins, gems=gems), show_alert=True)
    text, kb = await _build_quests_view(user["id"], lang, repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)
