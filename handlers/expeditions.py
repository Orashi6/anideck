from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import BP_XP_SOURCES, EXPEDITION_DURATIONS
from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from services.phase2 import calc_expedition_rewards
from utils.formatting import RARITY_EMOJI, escape_html, format_duration
from utils.i18n import I18n

router = Router(name="expeditions")


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _build_exp_view(
    user_id: int,
    lang: str,
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> tuple[str, InlineKeyboardMarkup]:
    fresh = await repo.get_user(user_id)
    max_slots = await p2repo.get_max_expedition_slots(fresh)
    exps = await p2repo.get_user_expeditions(user_id)
    now = datetime.now(timezone.utc)

    lines: List[str] = []
    kb_rows: List[List[InlineKeyboardButton]] = []
    for e in exps:
        ends_at = e["ends_at"]
        if ends_at.tzinfo is None:
            ends_at = ends_at.replace(tzinfo=timezone.utc)
        rem = int((ends_at - now).total_seconds())
        if rem <= 0:
            lines.append(
                i18n.t(
                    "expeditions.item_ready",
                    lang,
                    name=escape_html(e["name"]),
                    stars=e["stars"],
                    hours=e["duration_hours"],
                    coins=e["reward_coins"],
                    gems=e["reward_gems"],
                    shards=e["reward_shards"],
                )
            )
            kb_rows.append([InlineKeyboardButton(text=i18n.t("expeditions.btn_claim", lang, name=e["name"][:18]), callback_data=f"exp:claim:{e['id']}")])
        else:
            lines.append(
                i18n.t(
                    "expeditions.item_active",
                    lang,
                    name=escape_html(e["name"]),
                    stars=e["stars"],
                    hours=e["duration_hours"],
                    time_left=format_duration(rem, lang),
                    coins=e["reward_coins"],
                    gems=e["reward_gems"],
                    shards=e["reward_shards"],
                )
            )

    list_text = "\n\n".join(lines) if lines else i18n.t("expeditions.empty", lang)
    if len(exps) < max_slots:
        kb_rows.append([InlineKeyboardButton(text=i18n.t("expeditions.btn_send", lang), callback_data="exp:dur")])

    if int(fresh["extra_exp_slots"]) < 3:
        cost = int(await repo.get_setting("extra_exp_slot_gems", 80))
        kb_rows.append([InlineKeyboardButton(text=i18n.t("expeditions.btn_unlock_slot", lang, cost=cost), callback_data="exp:unlock")])

    text = i18n.t(
        "expeditions.title",
        lang,
        shards=fresh["shards"],
        active=len(exps),
        max_slots=max_slots,
        list_text=list_text,
    )
    return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)


@router.message(Command("expeditions"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.expeditions"))
async def cmd_expeditions(
    message: Message,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("expeditions_enabled", True)):
        await message.answer(i18n.t("common.feature_disabled", lang))
        return
    text, kb = await _build_exp_view(user["id"], lang, repo, p2repo, i18n)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "exp:menu")
async def cb_exp_menu(
    call: CallbackQuery,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("expeditions_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    await call.answer()
    text, kb = await _build_exp_view(user["id"], lang, repo, p2repo, i18n)
    if call.message.photo:
        await call.message.answer(text, reply_markup=kb)
    else:
        await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data == "exp:dur")
async def cb_exp_choose_dur(call: CallbackQuery, lang: str, i18n: I18n) -> None:
    await call.answer()
    rows = [
        [InlineKeyboardButton(text=i18n.t("expeditions.btn_dur", lang, hours=h, mult=m), callback_data=f"exp:pick:{h}")]
        for h, m in EXPEDITION_DURATIONS.items()
    ]
    rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="exp:menu")])
    await call.message.edit_text(i18n.t("expeditions.choose_duration", lang), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("exp:pick:"))
async def cb_exp_pick_card(call: CallbackQuery, user: Any, lang: str, p2repo: Phase2Repository, i18n: I18n) -> None:
    hours = int(call.data.split(":")[2])
    cards = await p2repo.get_available_expedition_cards(user["id"], limit=10)
    if not cards:
        await call.answer(i18n.t("expeditions.no_cards", lang), show_alert=True)
        return
    rows = []
    for c in cards:
        rew = calc_expedition_rewards(c["rarity"], int(c["stars"]), hours)
        lbl = f"{RARITY_EMOJI.get(c['rarity'], '⚪')} {c['name'][:15]} {c['stars']}⭐ ({rew['coins']}💰/{rew['shards']}🧩)"
        rows.append([InlineKeyboardButton(text=lbl, callback_data=f"exp:go:{hours}:{c['id']}")])
    rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="exp:dur")])
    await call.answer()
    await call.message.edit_text(i18n.t("expeditions.choose_card", lang, hours=hours), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("exp:go:"))
async def cb_exp_start(
    call: CallbackQuery,
    user: Any,
    lang: str,
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    parts = call.data.split(":")
    hours = int(parts[2])
    uc_id = int(parts[3])
    card = await repo.get_user_card_detail(uc_id, user_id=user["id"])
    if card is None:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    fresh = await repo.get_user(user["id"])
    max_slots = await p2repo.get_max_expedition_slots(fresh)
    rew = calc_expedition_rewards(card["rarity"], int(card["stars"]), hours)
    status, res = await p2repo.start_expedition(
        user["id"], uc_id, hours, rew["coins"], rew["gems"], rew["shards"], max_slots
    )
    if status == "no_slots":
        await call.answer(i18n.t("expeditions.no_slots_err", lang), show_alert=True)
        return
    if status != "ok" or res is None:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    await call.answer("✅!", show_alert=True)
    await call.message.answer(
        i18n.t(
            "expeditions.started",
            lang,
            name=escape_html(res["name"]),
            hours=hours,
            coins=rew["coins"],
            gems=rew["gems"],
            shards=rew["shards"],
        )
    )
    text, kb = await _build_exp_view(user["id"], lang, repo, p2repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("exp:claim:"))
async def cb_exp_claim(
    call: CallbackQuery,
    user: Any,
    lang: str,
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    exp_id = int(call.data.split(":")[2])
    status, res = await p2repo.claim_expedition(user["id"], exp_id)
    if status == "not_ready" and res:
        await call.answer(i18n.t("expeditions.not_ready", lang, time=format_duration(res["remaining"], lang)), show_alert=True)
        return
    if status != "ok" or res is None:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    await p2repo.add_bp_xp(user["id"], BP_XP_SOURCES["expedition_claim"])
    await call.answer(
        i18n.t("expeditions.claimed", lang, coins=res["reward_coins"], gems=res["reward_gems"], shards=res["reward_shards"]),
        show_alert=True,
    )
    text, kb = await _build_exp_view(user["id"], lang, repo, p2repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data == "exp:unlock")
async def cb_exp_unlock(
    call: CallbackQuery,
    user: Any,
    lang: str,
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    cost = int(await repo.get_setting("extra_exp_slot_gems", 80))
    status = await p2repo.unlock_extra_expedition_slot(user["id"], cost)
    if status == "max_slots":
        await call.answer(i18n.t("expeditions.max_slots_err", lang), show_alert=True)
        return
    if status == "insufficient_gems":
        await call.answer(i18n.t("gacha.err_not_enough_gems", lang, need=cost), show_alert=True)
        return
    await call.answer(i18n.t("expeditions.slot_unlocked", lang), show_alert=True)
    text, kb = await _build_exp_view(user["id"], lang, repo, p2repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)
