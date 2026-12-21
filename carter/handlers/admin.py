from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.keyboards import admin_main_kb, admin_rates_kb, admin_switches_kb, admin_user_kb
from bot.states import AdminStates
from config import CLASSES, Config, ELEMENTS, RARITY_ORDER
from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from services.jikan_sync import JikanSyncService
from utils.formatting import RARITY_EMOJI, escape_html, format_number
from utils.i18n import I18n

logger = logging.getLogger(__name__)
router = Router(name="admin")

SWITCH_KEYS = {
    "maintenance_mode",
    "arena_enabled",
    "gacha_enabled",
    "marketplace_enabled",
    "stars_enabled",
    "tower_enabled",
    "expeditions_enabled",
    "battle_pass_enabled",
    "trade_enabled",
    "auction_enabled",
    "achievements_enabled",
    "banners_enabled",
    "promo_enabled",
}


async def _admin_dashboard_text(lang: str, repo: Repository, p2repo: Phase2Repository, i18n: I18n) -> str:
    stats = await repo.get_admin_stats()
    p2 = await p2repo.get_phase2_admin_stats()
    base = i18n.t(
        "admin.title",
        lang,
        users=format_number(stats.get("total_users", 0)),
        active_today=format_number(stats.get("active_today", 0)),
        chests=format_number(stats.get("total_chests", 0)),
        catalog_cards=format_number(stats.get("catalog_cards", 0)),
        owned_cards=format_number(stats.get("total_owned_cards", 0)),
        battles=format_number(stats.get("total_battles", 0)),
        active_listings=format_number(stats.get("active_listings", 0)),
        stars=format_number(stats.get("total_stars", 0)),
        market_coins=format_number(stats.get("market_coins", 0)),
        market_gems=format_number(stats.get("market_gems", 0)),
    )
    extra = i18n.t(
        "admin.phase2_stats",
        lang,
        tower_max=p2.get("tower_max_floor", 0),
        exp_active=p2.get("exp_active", 0),
        exp_claimed=p2.get("exp_claimed", 0),
        bp_prem=p2.get("bp_premium_users", 0),
        trades=p2.get("trades_done", 0),
        auc_active=p2.get("auctions_active", 0),
        auc_settled=p2.get("auctions_settled", 0),
        ach=p2.get("ach_claimed", 0),
        promo=p2.get("promo_uses", 0),
    )
    return base + extra


async def _render_user_panel(target: Any, lang: str, i18n: I18n) -> tuple[str, InlineKeyboardMarkup]:
    status = i18n.t("admin.status_banned" if target["is_banned"] else "admin.status_active", lang)
    text = i18n.t(
        "admin.user_panel",
        lang,
        name=escape_html(target["first_name"]),
        username=escape_html(target["username"] or "-"),
        id=target["id"],
        coins=format_number(target["coins"]),
        gems=format_number(target["gems"]),
        spins=target["free_spins_bonus"],
        elo=target["elo"],
        status=status,
    )
    return text, admin_user_kb(i18n, lang, target["id"])


@router.message(Command("admin"))
async def cmd_admin(
    message: Message,
    lang: str,
    is_admin: bool,
    state: FSMContext,
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not is_admin:
        await message.answer(i18n.t("admin.not_admin", lang))
        return
    await state.clear()
    text = await _admin_dashboard_text(lang, repo, p2repo, i18n)
    await message.answer(text, reply_markup=admin_main_kb(i18n, lang))


@router.callback_query(F.data == "adm:main")
async def cb_admin_main(
    call: CallbackQuery,
    lang: str,
    is_admin: bool,
    state: FSMContext,
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not is_admin:
        await call.answer(i18n.t("admin.not_admin", lang), show_alert=True)
        return
    await state.clear()
    await call.answer()
    text = await _admin_dashboard_text(lang, repo, p2repo, i18n)
    if call.message.photo:
        await call.message.answer(text, reply_markup=admin_main_kb(i18n, lang))
    else:
        await call.message.edit_text(text, reply_markup=admin_main_kb(i18n, lang))


@router.callback_query(F.data == "adm:switches")
async def cb_admin_switches(
    call: CallbackQuery,
    lang: str,
    is_admin: bool,
    repo: Repository,
    i18n: I18n,
) -> None:
    if not is_admin:
        await call.answer(i18n.t("admin.not_admin", lang), show_alert=True)
        return
    settings = await repo.get_all_settings()
    await call.answer()
    await call.message.edit_text(
        i18n.t("admin.switches_title", lang),
        reply_markup=admin_switches_kb(i18n, lang, settings),
    )


@router.callback_query(F.data.startswith("adm:toggle:"))
async def cb_admin_toggle(
    call: CallbackQuery,
    lang: str,
    is_admin: bool,
    repo: Repository,
    i18n: I18n,
) -> None:
    if not is_admin:
        await call.answer(i18n.t("admin.not_admin", lang), show_alert=True)
        return
    key = call.data.split(":", 2)[2]
    if key not in SWITCH_KEYS:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    default = key != "maintenance_mode"
    await repo.toggle_setting(key, default=default)
    settings = await repo.get_all_settings()
    await call.answer()
    await call.message.edit_text(
        i18n.t("admin.switches_title", lang),
        reply_markup=admin_switches_kb(i18n, lang, settings),
    )


@router.callback_query(F.data == "adm:rates")
async def cb_admin_rates(call: CallbackQuery, lang: str, is_admin: bool, repo: Repository, i18n: I18n) -> None:
    if not is_admin:
        await call.answer(i18n.t("admin.not_admin", lang), show_alert=True)
        return
    rates = await repo.get_drop_rates()
    comm = float(await repo.get_setting("marketplace_commission_pct", 5.0))
    lines = [
        f"{RARITY_EMOJI[r]} {i18n.t(f'rarity.{r}', lang)} ({r}): <b>{rates[r]:g}%</b>"
        for r in RARITY_ORDER
    ]
    await call.answer()
    await call.message.edit_text(
        i18n.t("admin.rates_title", lang, rates="\n".join(lines), comm=f"{comm:g}"),
        reply_markup=admin_rates_kb(i18n, lang),
    )


@router.callback_query(F.data == "adm:edit_rates")
async def cb_edit_rates(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        await call.answer(i18n.t("admin.not_admin", lang), show_alert=True)
        return
    await state.set_state(AdminStates.editing_rates)
    await call.answer()
    await call.message.answer(i18n.t("admin.prompt_rates", lang))


@router.message(AdminStates.editing_rates)
async def msg_edit_rates(message: Message, lang: str, is_admin: bool, state: FSMContext, repo: Repository, i18n: I18n) -> None:
    if not is_admin:
        await state.clear()
        return
    parts = [p.strip() for p in (message.text or "").split(",")]
    if len(parts) != 5:
        await message.answer(i18n.t("admin.rates_invalid", lang))
        return
    try:
        vals = [float(p) for p in parts]
    except ValueError:
        await message.answer(i18n.t("admin.rates_invalid", lang))
        return
    if any(v < 0 for v in vals) or sum(vals) <= 0:
        await message.answer(i18n.t("admin.rates_invalid", lang))
        return
    new_rates = {r: round(v, 3) for r, v in zip(RARITY_ORDER, vals)}
    await repo.set_setting("drop_rates", new_rates)
    await state.clear()
    await message.answer(i18n.t("admin.rates_updated", lang, total=f"{sum(vals):g}"))


@router.callback_query(F.data == "adm:edit_comm")
async def cb_edit_comm(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        await call.answer(i18n.t("admin.not_admin", lang), show_alert=True)
        return
    await state.set_state(AdminStates.editing_commission)
    await call.answer()
    await call.message.answer(i18n.t("admin.prompt_comm", lang))


@router.message(AdminStates.editing_commission)
async def msg_edit_comm(message: Message, lang: str, is_admin: bool, state: FSMContext, repo: Repository, i18n: I18n) -> None:
    if not is_admin:
        await state.clear()
        return
    try:
        comm = float((message.text or "").strip().replace(",", "."))
    except ValueError:
        await message.answer(i18n.t("admin.comm_invalid", lang))
        return
    if not (0.0 <= comm <= 50.0):
        await message.answer(i18n.t("admin.comm_invalid", lang))
        return
    await repo.set_setting("marketplace_commission_pct", round(comm, 2))
    await state.clear()
    await message.answer(i18n.t("admin.comm_updated", lang, comm=f"{comm:g}"))


# ------------------------------------------------------------------
# USER MANAGEMENT
# ------------------------------------------------------------------

@router.callback_query(F.data == "adm:users")
async def cb_admin_users(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        await call.answer(i18n.t("admin.not_admin", lang), show_alert=True)
        return
    await state.set_state(AdminStates.lookup_user)
    await call.answer()
    await call.message.answer(i18n.t("admin.prompt_user_lookup", lang))


@router.message(AdminStates.lookup_user)
async def msg_lookup_user(message: Message, lang: str, is_admin: bool, state: FSMContext, repo: Repository, i18n: I18n) -> None:
    if not is_admin:
        await state.clear()
        return
    target = await repo.find_user_by_identifier(message.text or "")
    if target is None:
        await message.answer(i18n.t("admin.user_not_found", lang))
        return
    await state.clear()
    text, kb = await _render_user_panel(target, lang, i18n)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("adm:u_coins:"))
async def cb_adm_give_coins(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        return
    target_id = int(call.data.split(":")[2])
    await state.set_state(AdminStates.give_coins_amount)
    await state.update_data(adm_target_id=target_id)
    await call.answer()
    await call.message.answer(i18n.t("admin.prompt_amount", lang))


@router.message(AdminStates.give_coins_amount)
async def msg_adm_give_coins(message: Message, lang: str, is_admin: bool, state: FSMContext, repo: Repository, i18n: I18n) -> None:
    if not is_admin:
        await state.clear()
        return
    try:
        delta = int((message.text or "").strip())
    except ValueError:
        await message.answer(i18n.t("admin.amount_invalid", lang))
        return
    data = await state.get_data()
    target_id = int(data["adm_target_id"])
    await state.clear()
    updated = await repo.adjust_currency(target_id, coins_delta=delta)
    if updated is None:
        await message.answer(i18n.t("common.error_generic", lang))
        return
    await message.answer(i18n.t("admin.amount_updated", lang, coins=format_number(updated["coins"]), gems=format_number(updated["gems"])))


@router.callback_query(F.data.startswith("adm:u_gems:"))
async def cb_adm_give_gems(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        return
    target_id = int(call.data.split(":")[2])
    await state.set_state(AdminStates.give_gems_amount)
    await state.update_data(adm_target_id=target_id)
    await call.answer()
    await call.message.answer(i18n.t("admin.prompt_amount", lang))


@router.message(AdminStates.give_gems_amount)
async def msg_adm_give_gems(message: Message, lang: str, is_admin: bool, state: FSMContext, repo: Repository, i18n: I18n) -> None:
    if not is_admin:
        await state.clear()
        return
    try:
        delta = int((message.text or "").strip())
    except ValueError:
        await message.answer(i18n.t("admin.amount_invalid", lang))
        return
    data = await state.get_data()
    target_id = int(data["adm_target_id"])
    await state.clear()
    updated = await repo.adjust_currency(target_id, gems_delta=delta)
    if updated is None:
        await message.answer(i18n.t("common.error_generic", lang))
        return
    await message.answer(i18n.t("admin.amount_updated", lang, coins=format_number(updated["coins"]), gems=format_number(updated["gems"])))


@router.callback_query(F.data.startswith("adm:u_card:"))
async def cb_adm_give_card(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        return
    target_id = int(call.data.split(":")[2])
    await state.set_state(AdminStates.give_card_search)
    await state.update_data(adm_target_id=target_id)
    await call.answer()
    await call.message.answer(i18n.t("admin.prompt_card_search", lang))


@router.message(AdminStates.give_card_search)
async def msg_adm_give_card(message: Message, lang: str, is_admin: bool, state: FSMContext, repo: Repository, i18n: I18n) -> None:
    if not is_admin:
        await state.clear()
        return
    data = await state.get_data()
    target_id = int(data["adm_target_id"])
    cards = await repo.search_cards(message.text or "", limit=8)
    if not cards:
        await message.answer(i18n.t("common.empty", lang))
        return
    if len(cards) == 1:
        await state.clear()
        card, _ = await repo.grant_card_to_user(target_id, cards[0]["id"], stars=1, quantity=1)
        await message.answer(i18n.t("admin.card_granted", lang, name=escape_html(card["name"])))
        return
    rows = [
        [InlineKeyboardButton(text=f"#{c['id']} {RARITY_EMOJI[c['rarity']]} {c['name']} ({c['anime_title'][:16]})", callback_data=f"adm:grant:{target_id}:{c['id']}")]
        for c in cards
    ]
    await message.answer(i18n.t("admin.prompt_card_search", lang), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("adm:grant:"))
async def cb_adm_grant_card(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, repo: Repository, i18n: I18n) -> None:
    if not is_admin:
        return
    parts = call.data.split(":")
    target_id, card_id = int(parts[2]), int(parts[3])
    await state.clear()
    card, _ = await repo.grant_card_to_user(target_id, card_id, stars=1, quantity=1)
    await call.answer("✅", show_alert=True)
    await call.message.answer(i18n.t("admin.card_granted", lang, name=escape_html(card["name"])))


@router.callback_query(F.data.startswith("adm:u_vip:"))
async def cb_adm_give_vip(call: CallbackQuery, lang: str, is_admin: bool, repo: Repository, i18n: I18n) -> None:
    if not is_admin:
        return
    target_id = int(call.data.split(":")[2])
    target = await repo.grant_vip_days(target_id, 30)
    await call.answer(i18n.t("admin.vip_granted", lang), show_alert=True)
    text, kb = await _render_user_panel(target, lang, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("adm:u_ban:"))
async def cb_adm_toggle_ban(call: CallbackQuery, lang: str, is_admin: bool, repo: Repository, i18n: I18n) -> None:
    if not is_admin:
        return
    target_id = int(call.data.split(":")[2])
    existing = await repo.get_user(target_id)
    if existing is None:
        await call.answer(i18n.t("admin.user_not_found", lang), show_alert=True)
        return
    new_banned = not bool(existing["is_banned"])
    updated = await repo.set_user_ban(target_id, new_banned, reason="Admin action" if new_banned else None)
    status = i18n.t("admin.status_banned" if new_banned else "admin.status_active", lang)
    await call.answer(i18n.t("admin.ban_toggled", lang, status=status), show_alert=True)
    text, kb = await _render_user_panel(updated, lang, i18n)
    await call.message.edit_text(text, reply_markup=kb)


# ------------------------------------------------------------------
# BROADCAST
# ------------------------------------------------------------------

@router.callback_query(F.data == "adm:broadcast")
async def cb_admin_broadcast(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        return
    await state.set_state(AdminStates.broadcast_content)
    await call.answer()
    await call.message.answer(i18n.t("admin.prompt_broadcast_text", lang))


@router.message(AdminStates.broadcast_content)
async def msg_broadcast_content(message: Message, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        await state.clear()
        return
    photo_id = message.photo[-1].file_id if message.photo else None
    text = message.caption if photo_id else (message.html_text or message.text or "")
    await state.update_data(bc_photo=photo_id, bc_text=text)
    await state.set_state(AdminStates.broadcast_button)
    await message.answer(i18n.t("admin.prompt_broadcast_btn", lang))


@router.message(AdminStates.broadcast_button)
async def msg_broadcast_send(
    message: Message,
    bot: Bot,
    lang: str,
    is_admin: bool,
    state: FSMContext,
    repo: Repository,
    i18n: I18n,
) -> None:
    if not is_admin:
        await state.clear()
        return
    raw_btn = (message.text or "").strip()
    markup = None
    if raw_btn and raw_btn != "-" and "|" in raw_btn:
        label, url = [p.strip() for p in raw_btn.split("|", 1)]
        if label and url.startswith(("http://", "https://", "tg://")):
            markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label, url=url)]])

    data = await state.get_data()
    photo_id = data.get("bc_photo")
    text = data.get("bc_text", "")
    await state.clear()

    user_ids = await repo.get_all_active_user_ids()
    await message.answer(i18n.t("admin.broadcast_started", lang, count=len(user_ids)))

    sent = 0
    failed = 0
    for uid in user_ids:
        try:
            if photo_id:
                await bot.send_photo(uid, photo=photo_id, caption=text, reply_markup=markup)
            else:
                await bot.send_message(uid, text, reply_markup=markup)
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.04)

    await message.answer(i18n.t("admin.broadcast_done", lang, sent=sent, failed=failed))


# ------------------------------------------------------------------
# ADD CARD MANUALLY & JIKAN BATCH IMPORT
# ------------------------------------------------------------------

@router.callback_query(F.data == "adm:add_card")
async def cb_add_card(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        return
    await state.set_state(AdminStates.add_card)
    await call.answer()
    await call.message.answer(i18n.t("admin.prompt_add_card", lang))


@router.message(AdminStates.add_card)
async def msg_add_card(message: Message, lang: str, is_admin: bool, state: FSMContext, repo: Repository, i18n: I18n) -> None:
    if not is_admin:
        await state.clear()
        return
    parts = [p.strip() for p in (message.text or "").split("|")]
    if len(parts) < 9:
        await message.answer(i18n.t("admin.add_card_invalid", lang))
        return
    try:
        name, anime, rarity, element, char_class = parts[:5]
        rarity = rarity.lower()
        element = element.lower()
        char_class = char_class.lower()
        if rarity not in RARITY_ORDER or element not in ELEMENTS or char_class not in CLASSES:
            raise ValueError("invalid enum")
        hp, atk, defense, spd = int(parts[5]), int(parts[6]), int(parts[7]), int(parts[8])
        image_url = parts[9] if len(parts) >= 10 and parts[9] != "-" else None
    except ValueError:
        await message.answer(i18n.t("admin.add_card_invalid", lang))
        return

    card = await repo.upsert_card(
        name=name,
        anime_title=anime,
        rarity=rarity,
        element=element,
        char_class=char_class,
        base_hp=max(1, hp),
        base_atk=max(1, atk),
        base_def=max(1, defense),
        base_spd=max(1, spd),
        image_url=image_url,
        description_uz=f"{anime} olamidan {name}.",
        description_ru=f"{name} из аниме {anime}.",
        source="manual",
    )
    await state.clear()
    await message.answer(i18n.t("admin.add_card_ok", lang, id=card["id"], name=escape_html(card["name"]), rarity=rarity))


@router.callback_query(F.data == "adm:jikan")
async def cb_jikan_prompt(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        return
    await state.set_state(AdminStates.jikan_count)
    await call.answer()
    await call.message.answer(i18n.t("admin.prompt_jikan_count", lang))


@router.message(AdminStates.jikan_count)
async def msg_jikan_import(
    message: Message,
    lang: str,
    is_admin: bool,
    state: FSMContext,
    repo: Repository,
    config: Config,
    i18n: I18n,
) -> None:
    if not is_admin:
        await state.clear()
        return
    raw = (message.text or "").strip()
    if not raw.isdigit() or not (1 <= int(raw) <= 50):
        await message.answer(i18n.t("admin.jikan_invalid", lang))
        return
    count = int(raw)
    await state.clear()
    await message.answer(i18n.t("admin.jikan_started", lang, count=count))

    sync = JikanSyncService(
        repo=repo,
        base_url=config.jikan_base_url,
        delay_sec=config.jikan_delay_sec,
        cache_dir=config.cards_cache_dir,
    )
    imported, errors = await sync.sync_top_characters(limit=count)
    await message.answer(i18n.t("admin.jikan_done", lang, imported=imported, errors=errors))


# ------------------------------------------------------------------
# PHASE 2: BANNERS, PROMO CODES, AUCTION SETTLE, TOWER PAYOUT
# ------------------------------------------------------------------

@router.callback_query(F.data == "adm:banner")
async def cb_admin_banner(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        return
    await state.set_state(AdminStates.create_banner)
    await call.answer()
    await call.message.answer(i18n.t("admin.prompt_banner", lang))


@router.message(AdminStates.create_banner)
async def msg_admin_banner(
    message: Message,
    user: Any,
    lang: str,
    is_admin: bool,
    state: FSMContext,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not is_admin:
        await state.clear()
        return
    raw = (message.text or "").strip()
    if raw.lower() == "off":
        await p2repo.deactivate_banners()
        await state.clear()
        await message.answer(i18n.t("admin.banner_off", lang))
        return
    parts = [p.strip() for p in raw.split("|")]
    if len(parts) < 5:
        await message.answer(i18n.t("admin.add_card_invalid", lang))
        return
    try:
        title, anime = parts[0], parts[1]
        mult = max(1.0, float(parts[2]))
        days = max(1, int(parts[3]))
        cost_gems = max(1, int(parts[4]))
    except ValueError:
        await message.answer(i18n.t("admin.add_card_invalid", lang))
        return
    await p2repo.create_banner(
        title=title,
        anime_title=anime,
        rate_multiplier=mult,
        duration_days=days,
        cost_gems=cost_gems,
        created_by=user["id"],
    )
    await state.clear()
    await message.answer(i18n.t("admin.banner_created", lang, title=escape_html(title), anime=escape_html(anime), mult=f"{mult:g}", days=days))


@router.callback_query(F.data == "adm:promo")
async def cb_admin_promo(call: CallbackQuery, lang: str, is_admin: bool, state: FSMContext, i18n: I18n) -> None:
    if not is_admin:
        return
    await state.set_state(AdminStates.create_promo)
    await call.answer()
    await call.message.answer(i18n.t("admin.prompt_promo", lang))


@router.message(AdminStates.create_promo)
async def msg_admin_promo(
    message: Message,
    user: Any,
    lang: str,
    is_admin: bool,
    state: FSMContext,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not is_admin:
        await state.clear()
        return
    parts = [p.strip() for p in (message.text or "").split("|")]
    if len(parts) < 7:
        await message.answer(i18n.t("admin.add_card_invalid", lang))
        return
    try:
        code = parts[0].upper()
        coins, gems, spins = int(parts[1]), int(parts[2]), int(parts[3])
        max_uses, days, card_id = int(parts[4]), int(parts[5]), int(parts[6])
    except ValueError:
        await message.answer(i18n.t("admin.add_card_invalid", lang))
        return
    promo = await p2repo.create_promo(
        code=code,
        reward_coins=max(0, coins),
        reward_gems=max(0, gems),
        reward_spins=max(0, spins),
        reward_card_id=card_id if card_id > 0 else None,
        max_uses=max(1, max_uses),
        expires_days=max(0, days),
        created_by=user["id"],
    )
    await state.clear()
    await message.answer(i18n.t("admin.promo_created", lang, code=promo["code"], uses=promo["max_uses"]))


@router.callback_query(F.data == "adm:settle_auc")
async def cb_admin_settle_auctions(
    call: CallbackQuery,
    bot: Bot,
    lang: str,
    is_admin: bool,
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not is_admin:
        return
    settled = await p2repo.settle_expired_auctions()
    await _notify_settled_auctions(bot, settled, repo, i18n)
    await call.answer(i18n.t("admin.auctions_settled", lang, count=len(settled)), show_alert=True)


@router.callback_query(F.data == "adm:tower_payout")
async def cb_admin_tower_payout(
    call: CallbackQuery,
    lang: str,
    is_admin: bool,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not is_admin:
        return
    payouts = await p2repo.payout_tower_weekly()
    await call.answer(i18n.t("admin.tower_paid", lang, count=len(payouts)), show_alert=True)


async def _notify_settled_auctions(bot: Bot, settled: List[Dict[str, Any]], repo: Repository, i18n: I18n) -> None:
    for item in settled:
        seller = await repo.get_user(item["seller_id"])
        s_lang = seller["language"] if seller else "uz"
        s_curr = i18n.t(f"common.{item['currency']}", s_lang)
        try:
            if item["winner_id"]:
                await bot.send_message(
                    item["seller_id"],
                    i18n.t("auction.settled_seller", s_lang, id=item["auction_id"], name=escape_html(item["card_name"]), stars=item["stars"], payout=format_number(item["payout"]), curr=s_curr),
                )
                winner = await repo.get_user(item["winner_id"])
                w_lang = winner["language"] if winner else "uz"
                await bot.send_message(
                    item["winner_id"],
                    i18n.t("auction.settled_winner", w_lang, id=item["auction_id"], name=escape_html(item["card_name"]), stars=item["stars"]),
                )
            else:
                await bot.send_message(
                    item["seller_id"],
                    i18n.t("auction.settled_no_bids", s_lang, id=item["auction_id"], name=escape_html(item["card_name"])),
                )
        except Exception as exc:
            logger.debug("Auction notify failed: %s", exc)
