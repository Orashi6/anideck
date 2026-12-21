from __future__ import annotations

from typing import Any, Dict, List

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import BP_MAX_LEVEL, BP_XP_PER_LEVEL
from database.repositories_phase2 import Phase2Repository
from services.phase2 import format_bp_reward_short, get_bp_level_rewards
from utils.formatting import RARITY_EMOJI, escape_html
from utils.i18n import I18n

router = Router(name="battle_pass")


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _build_bp_view(user_id: int, lang: str, p2repo: Phase2Repository, i18n: I18n) -> tuple[str, InlineKeyboardMarkup]:
    season, prog = await p2repo.get_bp_progress(user_id)
    lvl = int(prog["level"])
    xp = int(prog["xp"])
    is_prem = bool(prog["is_premium"])
    c_free = {int(x) for x in prog["claimed_free_levels"]}
    c_prem = {int(x) for x in prog["claimed_prem_levels"]}

    start_lvl = max(1, min(BP_MAX_LEVEL - 9, lvl - 2))
    rows: List[str] = []
    for lv in range(start_lvl, min(BP_MAX_LEVEL, start_lvl + 9) + 1):
        free_r, prem_r = get_bp_level_rewards(lv)
        free_s = "✅" if lv in c_free else ("🎁" if lv <= lvl else "🔒")
        prem_s = "✅" if lv in c_prem else (("🎁" if lv <= lvl else "🔒") if is_prem else "👑")
        rows.append(
            i18n.t(
                "battle_pass.row",
                lang,
                lvl=lv,
                free_s=free_s,
                free_r=format_bp_reward_short(free_r),
                prem_s=prem_s,
                prem_r=format_bp_reward_short(prem_r),
            )
        )

    next_xp = min(BP_MAX_LEVEL, lvl) * BP_XP_PER_LEVEL
    ends_str = season["ends_at"].strftime("%Y-%m-%d")
    status = i18n.t("battle_pass.status_premium" if is_prem else "battle_pass.status_free", lang)
    text = i18n.t(
        "battle_pass.title",
        lang,
        season=escape_html(season["title"]),
        level=lvl,
        xp=xp,
        next_xp=next_xp,
        status=status,
        ends=ends_str,
        rows="\n".join(rows),
    )

    kb_rows: List[List[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=i18n.t("battle_pass.btn_claim_all", lang), callback_data="bp:claim_all")]
    ]
    if not is_prem:
        kb_rows.append([InlineKeyboardButton(text=i18n.t("battle_pass.btn_buy_prem", lang), callback_data="shop:buy:battle_pass_premium")])
    return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)


@router.message(Command("pass"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.battle_pass"))
async def cmd_battle_pass(
    message: Message,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("battle_pass_enabled", True)):
        await message.answer(i18n.t("common.feature_disabled", lang))
        return
    text, kb = await _build_bp_view(user["id"], lang, p2repo, i18n)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "bp:menu")
async def cb_bp_menu(call: CallbackQuery, user: Any, lang: str, settings: Dict[str, Any], p2repo: Phase2Repository, i18n: I18n) -> None:
    if not bool(settings.get("battle_pass_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    await call.answer()
    text, kb = await _build_bp_view(user["id"], lang, p2repo, i18n)
    await call.message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "bp:claim_all")
async def cb_bp_claim_all(
    call: CallbackQuery,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("battle_pass_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    _, prog = await p2repo.get_bp_progress(user["id"])
    lvl = int(prog["level"])
    is_prem = bool(prog["is_premium"])
    c_free = {int(x) for x in prog["claimed_free_levels"]}
    c_prem = {int(x) for x in prog["claimed_prem_levels"]}

    count = 0
    total_coins = 0
    total_gems = 0
    total_spins = 0
    cards_won: List[Dict[str, Any]] = []

    for lv in range(1, lvl + 1):
        free_r, prem_r = get_bp_level_rewards(lv)
        if lv not in c_free:
            st, res = await p2repo.claim_bp_reward(user["id"], "free", lv, free_r)
            if st == "ok" and res:
                count += 1
                total_coins += int(free_r.get("coins", 0))
                total_gems += int(free_r.get("gems", 0))
                total_spins += int(free_r.get("spins", 0))
                if res.get("card"):
                    cards_won.append(res["card"])
        if is_prem and lv not in c_prem:
            st, res = await p2repo.claim_bp_reward(user["id"], "prem", lv, prem_r)
            if st == "ok" and res:
                count += 1
                total_coins += int(prem_r.get("coins", 0))
                total_gems += int(prem_r.get("gems", 0))
                total_spins += int(prem_r.get("spins", 0))
                if res.get("card"):
                    cards_won.append(res["card"])

    if count == 0:
        await call.answer(i18n.t("battle_pass.claim_none", lang), show_alert=True)
        return

    msg = i18n.t("battle_pass.claim_ok", lang, count=count, coins=total_coins, gems=total_gems, spins=total_spins)
    for c in cards_won:
        rar = c["rarity"]
        r_lbl = f"{RARITY_EMOJI.get(rar, '⚪')} {i18n.t(f'rarity.{rar}', lang)}"
        msg += "\n" + i18n.t("battle_pass.card_bonus", lang, name=escape_html(c["name"]), rarity=r_lbl)
    await call.answer("🎉!", show_alert=True)
    await call.message.answer(msg)
    text, kb = await _build_bp_view(user["id"], lang, p2repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)
