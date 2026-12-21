from __future__ import annotations

from typing import Any, Dict

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import TOWER_WEEKLY_REWARDS
from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from handlers.arena import _push_battle_view
from services.battle import BattleFighter, BattleManager, BattlePlayer
from services.card_renderer import CardRenderer
from services.phase2 import build_tower_enemy_deck, calc_tower_floor_rewards
from utils.formatting import escape_html, format_number
from utils.i18n import I18n

router = Router(name="tower")

MEDALS = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _build_tower_view(user_id: int, lang: str, p2repo: Phase2Repository, i18n: I18n) -> tuple[str, InlineKeyboardMarkup]:
    prog = await p2repo.get_tower_progress(user_id)
    floor = int(prog["current_floor"])
    rew = calc_tower_floor_rewards(floor)
    boss_tag = i18n.t("tower.boss_tag", lang) if rew["is_boss"] else ""
    bonus_txt = i18n.t("tower.bonus_boss", lang) if rew["is_boss"] else (i18n.t("tower.bonus_spin", lang) if rew["spins"] > 0 else "")
    text = i18n.t(
        "tower.title",
        lang,
        current=floor,
        boss_tag=boss_tag,
        highest=prog["highest_floor"],
        weekly=prog["weekly_floor"],
        coins=format_number(rew["coins"]),
        gems=format_number(rew["gems"]),
        bonus_txt=bonus_txt,
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=i18n.t("tower.btn_fight", lang, floor=floor), callback_data=f"twr:fight:{floor}")],
            [InlineKeyboardButton(text=i18n.t("tower.btn_weekly_top", lang), callback_data="twr:top")],
        ]
    )
    return text, kb


@router.message(Command("tower"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.tower"))
async def cmd_tower(
    message: Message,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("tower_enabled", True)):
        await message.answer(i18n.t("common.feature_disabled", lang))
        return
    text, kb = await _build_tower_view(user["id"], lang, p2repo, i18n)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "twr:menu")
async def cb_tower_menu(
    call: CallbackQuery,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("tower_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    await call.answer()
    text, kb = await _build_tower_view(user["id"], lang, p2repo, i18n)
    await call.message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "twr:top")
async def cb_tower_top(call: CallbackQuery, lang: str, p2repo: Phase2Repository, i18n: I18n) -> None:
    await call.answer()
    top = await p2repo.get_tower_weekly_leaderboard(limit=10)
    if not top:
        rows_txt = i18n.t("leaderboard.empty", lang)
    else:
        lines = []
        for idx, row in enumerate(top):
            medal = MEDALS[idx] if idx < len(MEDALS) else f"{idx + 1}."
            gems = TOWER_WEEKLY_REWARDS[idx] if idx < len(TOWER_WEEKLY_REWARDS) else 5
            lines.append(
                i18n.t(
                    "tower.weekly_row",
                    lang,
                    medal=medal,
                    name=escape_html(row["first_name"] or row["username"] or f"ID {row['id']}"),
                    floor=row["floor"],
                    gems=gems,
                )
            )
        rows_txt = "\n".join(lines)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="twr:menu")]])
    await call.message.edit_text(i18n.t("tower.weekly_title", lang, rows=rows_txt), reply_markup=kb)


@router.callback_query(F.data.startswith("twr:fight:"))
async def cb_tower_fight(
    call: CallbackQuery,
    bot: Bot,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    p2repo: Phase2Repository,
    battle_manager: BattleManager,
    renderer: CardRenderer,
    i18n: I18n,
) -> None:
    if not bool(settings.get("tower_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    deck = await repo.get_user_deck(user["id"])
    if len(deck) < 3:
        await call.answer(i18n.t("deck.need_3_cards", lang, count=len(deck)), show_alert=True)
        return

    prog = await p2repo.get_tower_progress(user["id"])
    floor = int(prog["current_floor"])
    rows = await repo.pool.fetch("SELECT * FROM cards WHERE is_active = TRUE ORDER BY RANDOM() LIMIT 18")
    catalog = [dict(r) for r in rows]
    if not catalog:
        await call.answer(i18n.t("common.no_cards_in_catalog", lang), show_alert=True)
        return

    enemy_cards = build_tower_enemy_deck(floor, catalog)
    p0 = BattlePlayer(
        user_id=user["id"],
        name=user["first_name"] or "Player",
        elo=int(user["elo"]),
        fighters=[BattleFighter.from_card_dict(c) for c in deck],
        lang=lang,
        chat_id=call.message.chat.id,
    )
    p1 = BattlePlayer(
        user_id=None,
        name=f"Tower F{floor}",
        elo=int(user["elo"]),
        fighters=[BattleFighter.from_card_dict(c) for c in enemy_cards],
        is_bot=True,
    )
    await call.answer()
    session = battle_manager.create_session("tower", p0, p1, tower_floor=floor)
    if session.active_side == 1 and session.players[1].is_bot:
        action, sw = session.choose_bot_action(1)
        session.apply_action(1, action, sw)
    await _push_battle_view(bot, session, 0, i18n, renderer, force_new=True)
