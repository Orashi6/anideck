from __future__ import annotations

import math
from typing import Any, Dict, List

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.keyboards import card_detail_kb, collection_kb, deck_kb
from config import BP_XP_SOURCES, Config, RARITY_ORDER, RARITY_SELL_COINS, STAR_UPGRADE_COINS, STAR_UPGRADE_DUPLICATES
from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from services.card_renderer import CardRenderer
from services.quests import DAILY_QUEST_DEFS
from utils.formatting import ELEMENT_EMOJI, RARITY_EMOJI, escape_html, format_number, format_stars
from utils.i18n import I18n

router = Router(name="collection")

SORT_CYCLE = ["power", "rarity", "stars", "newest"]


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _get_filters(state: FSMContext) -> Dict[str, Any]:
    data = await state.get_data()
    return {
        "rarity": data.get("col_rarity"),
        "stars": data.get("col_stars"),
        "anime": data.get("col_anime"),
        "sort_by": data.get("col_sort", "power"),
    }


def _describe_filters(f: Dict[str, Any], i18n: I18n, lang: str) -> str:
    parts: List[str] = []
    if f["rarity"]:
        parts.append(i18n.t(f"rarity.{f['rarity']}", lang))
    if f["stars"]:
        parts.append(f"{f['stars']}⭐")
    if f["anime"]:
        parts.append(str(f["anime"]))
    return ", ".join(parts) if parts else i18n.t("common.all", lang)


async def _render_collection_page(
    user_id: int,
    lang: str,
    page: int,
    state: FSMContext,
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> tuple[str, InlineKeyboardMarkup]:
    f = await _get_filters(state)
    cards, total = await repo.list_user_cards(
        user_id,
        rarity=f["rarity"],
        stars=f["stars"],
        anime=f["anime"],
        sort_by=f["sort_by"],
        page=page,
        per_page=config.cards_per_page,
    )
    pages = max(1, math.ceil(total / config.cards_per_page))
    if page > pages:
        page = pages
        cards, total = await repo.list_user_cards(
            user_id,
            rarity=f["rarity"],
            stars=f["stars"],
            anime=f["anime"],
            sort_by=f["sort_by"],
            page=page,
            per_page=config.cards_per_page,
        )

    header = i18n.t(
        "collection.title",
        lang,
        total=total,
        page=page,
        pages=pages,
        filter_info=_describe_filters(f, i18n, lang),
        sort_info=i18n.t(f"collection.sort_{f['sort_by']}", lang),
    )
    if total == 0:
        header += "\n\n" + i18n.t("collection.empty", lang)
    kb = collection_kb(i18n, lang, cards, page, pages, f["sort_by"])
    return header, kb


@router.message(Command("collection"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.collection"))
async def cmd_collection(
    message: Message,
    user: Any,
    lang: str,
    state: FSMContext,
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    text, kb = await _render_collection_page(user["id"], lang, 1, state, repo, i18n, config)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("col:list:"))
async def cb_collection_list(
    call: CallbackQuery,
    user: Any,
    lang: str,
    state: FSMContext,
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    page = max(1, int(call.data.split(":")[2]))
    await call.answer()
    text, kb = await _render_collection_page(user["id"], lang, page, state, repo, i18n, config)
    if call.message.photo:
        await call.message.answer(text, reply_markup=kb)
    else:
        await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data == "col:cycle_sort")
async def cb_cycle_sort(
    call: CallbackQuery,
    user: Any,
    lang: str,
    state: FSMContext,
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    data = await state.get_data()
    cur = data.get("col_sort", "power")
    nxt = SORT_CYCLE[(SORT_CYCLE.index(cur) + 1) % len(SORT_CYCLE)] if cur in SORT_CYCLE else "power"
    await state.update_data(col_sort=nxt)
    await call.answer()
    text, kb = await _render_collection_page(user["id"], lang, 1, state, repo, i18n, config)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data == "col:reset")
async def cb_reset_filters(
    call: CallbackQuery,
    user: Any,
    lang: str,
    state: FSMContext,
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    await state.update_data(col_rarity=None, col_stars=None, col_anime=None, col_sort="power")
    await call.answer()
    text, kb = await _render_collection_page(user["id"], lang, 1, state, repo, i18n, config)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data == "col:filter_rarity")
async def cb_filter_rarity_menu(call: CallbackQuery, lang: str, i18n: I18n) -> None:
    await call.answer()
    rows = [
        [InlineKeyboardButton(text=f"{RARITY_EMOJI[r]} {i18n.t(f'rarity.{r}', lang)}", callback_data=f"col:set_rarity:{r}")]
        for r in RARITY_ORDER
    ]
    rows.append([InlineKeyboardButton(text=i18n.t("common.all", lang), callback_data="col:set_rarity:all")])
    rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="col:list:1")])
    await call.message.edit_text(i18n.t("collection.choose_rarity", lang), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("col:set_rarity:"))
async def cb_set_rarity(
    call: CallbackQuery,
    user: Any,
    lang: str,
    state: FSMContext,
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    val = call.data.split(":")[2]
    await state.update_data(col_rarity=None if val == "all" else val)
    await call.answer()
    text, kb = await _render_collection_page(user["id"], lang, 1, state, repo, i18n, config)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data == "col:filter_stars")
async def cb_filter_stars_menu(call: CallbackQuery, lang: str, i18n: I18n) -> None:
    await call.answer()
    rows = [[InlineKeyboardButton(text=format_stars(s), callback_data=f"col:set_stars:{s}") for s in range(1, 6)]]
    rows.append([InlineKeyboardButton(text=i18n.t("common.all", lang), callback_data="col:set_stars:all")])
    rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="col:list:1")])
    await call.message.edit_text(i18n.t("collection.choose_stars", lang), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("col:set_stars:"))
async def cb_set_stars(
    call: CallbackQuery,
    user: Any,
    lang: str,
    state: FSMContext,
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    val = call.data.split(":")[2]
    await state.update_data(col_stars=None if val == "all" else int(val))
    await call.answer()
    text, kb = await _render_collection_page(user["id"], lang, 1, state, repo, i18n, config)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data == "col:filter_anime")
async def cb_filter_anime_menu(call: CallbackQuery, user: Any, lang: str, state: FSMContext, repo: Repository, i18n: I18n) -> None:
    await call.answer()
    animes = await repo.list_user_animes(user["id"])
    await state.update_data(col_anime_choices=animes)
    rows: List[List[InlineKeyboardButton]] = []
    for idx, title in enumerate(animes):
        rows.append([InlineKeyboardButton(text=title[:32], callback_data=f"col:set_anime:{idx}")])
    rows.append([InlineKeyboardButton(text=i18n.t("common.all", lang), callback_data="col:set_anime:all")])
    rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="col:list:1")])
    await call.message.edit_text(i18n.t("collection.choose_anime", lang), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("col:set_anime:"))
async def cb_set_anime(
    call: CallbackQuery,
    user: Any,
    lang: str,
    state: FSMContext,
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    val = call.data.split(":")[2]
    if val == "all":
        await state.update_data(col_anime=None)
    else:
        data = await state.get_data()
        choices: List[str] = data.get("col_anime_choices", [])
        idx = int(val)
        if 0 <= idx < len(choices):
            await state.update_data(col_anime=choices[idx])
    await call.answer()
    text, kb = await _render_collection_page(user["id"], lang, 1, state, repo, i18n, config)
    await call.message.edit_text(text, reply_markup=kb)


async def _send_card_detail(
    target_message: Message,
    user_id: int,
    uc_id: int,
    back_page: int,
    lang: str,
    repo: Repository,
    renderer: CardRenderer,
    i18n: I18n,
) -> None:
    card = await repo.get_user_card_detail(uc_id, user_id=user_id)
    if card is None:
        await target_message.answer(i18n.t("common.error_generic", lang))
        return

    rarity_lbl = i18n.t(f"rarity.{card['rarity']}", lang)
    el_lbl = i18n.t(f"element.{card['element']}", lang)
    cls_lbl = i18n.t(f"class.{card['char_class']}", lang)
    png = await renderer.render_card(dict(card), rarity_lbl, el_lbl, cls_lbl)

    stars = int(card["stars"])
    qty = int(card["quantity"])
    dupes = max(0, qty - 1)
    deck_info = (
        i18n.t("collection.in_deck_slot", lang, slot=card["deck_slot"])
        if card["deck_slot"]
        else i18n.t("collection.not_in_deck", lang)
    )
    desc = card["description_ru"] if lang == "ru" else card["description_uz"]
    desc = desc or f"{card['anime_title']}"
    upgrade_hint = (
        i18n.t("collection.upgrade_max", lang)
        if stars >= 5
        else i18n.t(
            "collection.upgrade_hint",
            lang,
            next_star=stars + 1,
            dupes_need=STAR_UPGRADE_DUPLICATES,
            coins=format_number(STAR_UPGRADE_COINS[stars]),
        )
    )
    sell_price = int(RARITY_SELL_COINS.get(card["rarity"], 40) * (1 + 0.35 * (stars - 1)))

    caption = i18n.t(
        "collection.card_detail",
        lang,
        name=escape_html(card["name"]),
        anime=escape_html(card["anime_title"]),
        rarity=f"{RARITY_EMOJI.get(card['rarity'], '⚪')} {rarity_lbl}",
        stars_str=format_stars(stars),
        stars=stars,
        element_emoji=ELEMENT_EMOJI.get(card["element"], "✨"),
        element=el_lbl,
        char_class=cls_lbl,
        hp=card["hp"],
        atk=card["atk"],
        def_=card["def"],
        spd=card["spd"],
        power=card["power"],
        qty=qty,
        dupes=dupes,
        deck_info=deck_info,
        desc=escape_html(desc[:260]),
        upgrade_hint=upgrade_hint,
    )
    await target_message.answer_photo(
        photo=BufferedInputFile(png, filename="card.png"),
        caption=caption,
        reply_markup=card_detail_kb(i18n, lang, card, back_page, sell_price),
    )


@router.callback_query(F.data.startswith("col:view:"))
async def cb_card_view(
    call: CallbackQuery,
    user: Any,
    lang: str,
    repo: Repository,
    renderer: CardRenderer,
    i18n: I18n,
) -> None:
    parts = call.data.split(":")
    uc_id = int(parts[2])
    back_page = int(parts[3]) if len(parts) > 3 else 1
    await call.answer()
    await _send_card_detail(call.message, user["id"], uc_id, back_page, lang, repo, renderer, i18n)


@router.callback_query(F.data.startswith("col:upgrade:"))
async def cb_card_upgrade(
    call: CallbackQuery,
    user: Any,
    lang: str,
    repo: Repository,
    p2repo: Phase2Repository,
    renderer: CardRenderer,
    i18n: I18n,
) -> None:
    uc_id = int(call.data.split(":")[2])
    status, upgraded = await repo.upgrade_user_card(user["id"], uc_id)
    if status == "max_star":
        await call.answer(i18n.t("collection.upgrade_err_max", lang), show_alert=True)
        return
    if status == "not_enough_dupes":
        await call.answer(i18n.t("collection.upgrade_err_dupes", lang), show_alert=True)
        return
    if status == "not_enough_coins":
        await call.answer(i18n.t("collection.upgrade_err_coins", lang), show_alert=True)
        return
    if status != "ok" or upgraded is None:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return

    await repo.ensure_daily_quests(user["id"], DAILY_QUEST_DEFS)
    await repo.increment_quest(user["id"], "upgrade_card", 1)
    await p2repo.add_bp_xp(user["id"], BP_XP_SOURCES["upgrade"])

    await call.answer("🎉 +1⭐!")
    await call.message.answer(
        i18n.t(
            "collection.upgrade_ok",
            lang,
            name=escape_html(upgraded["name"]),
            stars=upgraded["stars"],
            power=upgraded["power"],
        )
    )
    await _send_card_detail(call.message, user["id"], upgraded["id"], 1, lang, repo, renderer, i18n)


@router.callback_query(F.data.startswith("col:selldup:"))
async def cb_sell_duplicate(
    call: CallbackQuery,
    user: Any,
    lang: str,
    repo: Repository,
    i18n: I18n,
) -> None:
    uc_id = int(call.data.split(":")[2])
    status, coins_earned = await repo.sell_duplicate_card(user["id"], uc_id)
    if status == "no_duplicate":
        await call.answer(i18n.t("collection.sell_err_none", lang), show_alert=True)
        return
    if status != "ok":
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return

    await repo.ensure_daily_quests(user["id"], DAILY_QUEST_DEFS)
    await repo.increment_quest(user["id"], "upgrade_card", 1)
    await call.answer(f"+{coins_earned} 💰", show_alert=True)
    await call.message.answer(i18n.t("collection.sell_ok", lang, coins=format_number(coins_earned)))


# ------------------------------------------------------------------
# DECK MANAGEMENT
# ------------------------------------------------------------------

async def _build_deck_view(user_id: int, lang: str, repo: Repository, i18n: I18n) -> tuple[str, InlineKeyboardMarkup]:
    deck = await repo.get_user_deck(user_id)
    deck_map = {int(row["slot"]): row for row in deck}
    total_power = sum(int(row["power"]) for row in deck)
    lines = []
    for slot in (1, 2, 3):
        if slot in deck_map:
            c = deck_map[slot]
            content = (
                f"{RARITY_EMOJI.get(c['rarity'], '⚪')} <b>{escape_html(c['name'])}</b> "
                f"({c['stars']}⭐ • {ELEMENT_EMOJI.get(c['element'], '✨')} • 💥{c['power']})"
            )
        else:
            content = i18n.t("deck.slot_empty", lang)
        lines.append(i18n.t("deck.slot_line", lang, slot=slot, content=content))
    text = i18n.t(
        "deck.title",
        lang,
        total_power=format_number(total_power),
        slots_text="\n".join(lines),
    )
    return text, deck_kb(i18n, lang, deck_map)


@router.message(Command("deck"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.deck"))
async def cmd_deck(message: Message, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    text, kb = await _build_deck_view(user["id"], lang, repo, i18n)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "deck:view")
async def cb_deck_view(call: CallbackQuery, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    await call.answer()
    text, kb = await _build_deck_view(user["id"], lang, repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data == "deck:autofill")
async def cb_deck_autofill(call: CallbackQuery, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    await repo.auto_fill_deck(user["id"])
    await call.answer(i18n.t("deck.autofill_ok", lang), show_alert=True)
    text, kb = await _build_deck_view(user["id"], lang, repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("deck:clear:"))
async def cb_deck_clear(call: CallbackQuery, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    slot = int(call.data.split(":")[2])
    await repo.remove_deck_slot(user["id"], slot)
    await call.answer()
    text, kb = await _build_deck_view(user["id"], lang, repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("deck:pick:"))
async def cb_deck_pick(call: CallbackQuery, user: Any, lang: str, repo: Repository, i18n: I18n, config: Config) -> None:
    parts = call.data.split(":")
    slot = int(parts[2])
    page = max(1, int(parts[3]))
    cards, total = await repo.list_user_cards(user["id"], sort_by="power", page=page, per_page=config.cards_per_page)
    pages = max(1, math.ceil(total / config.cards_per_page))
    rows: List[List[InlineKeyboardButton]] = []
    for c in cards:
        mark = f" [S{c['deck_slot']}]" if c["deck_slot"] else ""
        label = f"{RARITY_EMOJI.get(c['rarity'], '⚪')} {c['name'][:18]} {c['stars']}⭐ [{c['power']}]{mark}"
        rows.append([InlineKeyboardButton(text=label, callback_data=f"deck:set:{slot}:{c['id']}")])
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton(text=i18n.t("common.prev", lang), callback_data=f"deck:pick:{slot}:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page}/{pages}", callback_data="noop"))
    if page < pages:
        nav.append(InlineKeyboardButton(text=i18n.t("common.next", lang), callback_data=f"deck:pick:{slot}:{page + 1}"))
    rows.append(nav)
    rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="deck:view")])
    await call.answer()
    await call.message.edit_text(i18n.t("deck.pick_card", lang, slot=slot), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("deck:set:"))
async def cb_deck_set(call: CallbackQuery, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    parts = call.data.split(":")
    slot = int(parts[2])
    uc_id = int(parts[3])
    status = await repo.set_deck_slot(user["id"], slot, uc_id)
    if status != "ok":
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    card = await repo.get_user_card_detail(uc_id, user_id=user["id"])
    await call.answer(i18n.t("collection.deck_set_ok", lang, name=card["name"] if card else "", slot=slot), show_alert=True)
    text, kb = await _build_deck_view(user["id"], lang, repo, i18n)
    if call.message.photo:
        await call.message.answer(text, reply_markup=kb)
    else:
        await call.message.edit_text(text, reply_markup=kb)
