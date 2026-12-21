from __future__ import annotations

import math
from typing import Any, Dict

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.keyboards import market_detail_kb, market_list_kb
from bot.states import MarketStates
from config import Config
from database.repositories import Repository
from utils.formatting import ELEMENT_EMOJI, RARITY_EMOJI, escape_html, format_number, format_stars
from utils.i18n import I18n

router = Router(name="marketplace")


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _build_market_page(
    user_id: int,
    lang: str,
    mode: str,
    page: int,
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> tuple[str, InlineKeyboardMarkup]:
    fresh = await repo.get_user(user_id)
    comm = float(await repo.get_setting("marketplace_commission_pct", 5.0))
    currency_filter = mode if mode in ("coins", "gems") else None
    seller_filter = user_id if mode == "mine" else None

    listings, total = await repo.list_market_listings(
        currency=currency_filter,
        seller_id=seller_filter,
        page=page,
        per_page=config.market_per_page,
    )
    pages = max(1, math.ceil(total / config.market_per_page))
    text = i18n.t(
        "marketplace.title",
        lang,
        comm=f"{comm:g}",
        coins=format_number(fresh["coins"]),
        gems=format_number(fresh["gems"]),
        page=page,
        pages=pages,
        total=total,
    )
    if not listings:
        text += "\n\n" + i18n.t("marketplace.empty", lang)
    else:
        lines = []
        for item in listings:
            curr = i18n.t(f"common.{item['currency']}", lang)
            r_lbl = i18n.t(f"rarity.{item['rarity']}", lang)
            lines.append(
                i18n.t(
                    "marketplace.listing_line",
                    lang,
                    id=item["id"],
                    stars=item["stars"],
                    name=escape_html(item["name"]),
                    rarity=f"{RARITY_EMOJI.get(item['rarity'], '⚪')} {r_lbl}",
                    price=format_number(item["price"]),
                    curr=curr,
                    seller=escape_html(item["seller_name"] or item["seller_username"] or "Player"),
                )
            )
        text += "\n\n" + "\n\n".join(lines)

    kb = market_list_kb(i18n, lang, listings, page, pages, mode)
    return text, kb


@router.message(Command("market"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.marketplace"))
async def cmd_marketplace(
    message: Message,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    if not bool(settings.get("marketplace_enabled", True)):
        await message.answer(i18n.t("common.feature_disabled", lang))
        return
    text, kb = await _build_market_page(user["id"], lang, "all", 1, repo, i18n, config)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("mkt:list:"))
async def cb_market_list(
    call: CallbackQuery,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    if not bool(settings.get("marketplace_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    parts = call.data.split(":")
    mode = parts[2]
    page = max(1, int(parts[3]))
    await call.answer()
    text, kb = await _build_market_page(user["id"], lang, mode, page, repo, i18n, config)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("mkt:view:"))
async def cb_market_view(
    call: CallbackQuery,
    user: Any,
    lang: str,
    repo: Repository,
    i18n: I18n,
) -> None:
    parts = call.data.split(":")
    listing_id = int(parts[2])
    back_page = int(parts[3]) if len(parts) > 3 else 1
    back_mode = parts[4] if len(parts) > 4 else "all"
    listing = await repo.get_market_listing(listing_id)
    if listing is None or listing["status"] != "active":
        await call.answer(i18n.t("marketplace.buy_err_gone", lang), show_alert=True)
        return

    curr = i18n.t(f"common.{listing['currency']}", lang)
    rarity_lbl = i18n.t(f"rarity.{listing['rarity']}", lang)
    text = i18n.t(
        "marketplace.listing_detail",
        lang,
        id=listing["id"],
        name=escape_html(listing["name"]),
        anime=escape_html(listing["anime_title"]),
        rarity=f"{RARITY_EMOJI.get(listing['rarity'], '⚪')} {rarity_lbl}",
        stars_str=format_stars(listing["stars"]),
        element_emoji=ELEMENT_EMOJI.get(listing["element"], "✨"),
        element=i18n.t(f"element.{listing['element']}", lang),
        char_class=i18n.t(f"class.{listing['char_class']}", lang),
        price=format_number(listing["price"]),
        curr=curr,
        seller=escape_html(listing["seller_name"] or listing["seller_username"] or "Player"),
        comm=f"{float(listing['commission_pct']):g}",
    )
    await call.answer()
    await call.message.edit_text(text, reply_markup=market_detail_kb(i18n, lang, listing, user["id"], back_page, back_mode))


@router.callback_query(F.data.startswith("mkt:buy:"))
async def cb_market_buy(
    call: CallbackQuery,
    bot: Bot,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    if not bool(settings.get("marketplace_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    listing_id = int(call.data.split(":")[2])
    status, res = await repo.buy_market_listing(user["id"], listing_id)
    if status == "insufficient_funds":
        await call.answer(i18n.t("marketplace.buy_err_funds", lang), show_alert=True)
        return
    if status == "own_listing":
        await call.answer(i18n.t("marketplace.buy_err_own", lang), show_alert=True)
        return
    if status != "ok" or res is None:
        await call.answer(i18n.t("marketplace.buy_err_gone", lang), show_alert=True)
        return

    card = res["card"]
    await call.answer("✅!", show_alert=True)
    await call.message.answer(
        i18n.t("marketplace.buy_ok", lang, name=escape_html(card["name"]), stars=card["stars"])
    )
    seller = await repo.get_user(res["seller_id"])
    if seller:
        s_lang = seller["language"]
        curr_s = i18n.t(f"common.{res['currency']}", s_lang)
        try:
            await bot.send_message(
                seller["id"],
                i18n.t(
                    "marketplace.sold_notify",
                    s_lang,
                    name=escape_html(card["name"]),
                    stars=card["stars"],
                    price=format_number(res["price"]),
                    curr=curr_s,
                    comm=format_number(res["commission"]),
                    payout=format_number(res["seller_payout"]),
                ),
            )
        except Exception:
            pass
    text, kb = await _build_market_page(user["id"], lang, "all", 1, repo, i18n, config)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("mkt:cancel:"))
async def cb_market_cancel(
    call: CallbackQuery,
    user: Any,
    lang: str,
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    listing_id = int(call.data.split(":")[2])
    status = await repo.cancel_market_listing(user["id"], listing_id)
    if status != "ok":
        await call.answer(i18n.t("marketplace.buy_err_gone", lang), show_alert=True)
        return
    await call.answer(i18n.t("marketplace.cancel_ok", lang), show_alert=True)
    text, kb = await _build_market_page(user["id"], lang, "mine", 1, repo, i18n, config)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("mkt:sell:"))
async def cb_market_sell_start(
    call: CallbackQuery,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("marketplace_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    uc_id = int(call.data.split(":")[2])
    card = await repo.get_user_card_detail(uc_id, user_id=user["id"])
    if card is None:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    if card["deck_slot"] and int(card["quantity"]) <= 1:
        await call.answer(i18n.t("marketplace.sell_in_deck", lang), show_alert=True)
        return

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=i18n.t("marketplace.btn_coins", lang), callback_data=f"mkt:scurr:{uc_id}:coins"),
                InlineKeyboardButton(text=i18n.t("marketplace.btn_gems", lang), callback_data=f"mkt:scurr:{uc_id}:gems"),
            ],
            [InlineKeyboardButton(text=i18n.t("common.cancel", lang), callback_data="mkt:sell_cancel")],
        ]
    )
    await call.answer()
    await call.message.answer(
        i18n.t("marketplace.sell_choose_curr", lang, name=escape_html(card["name"]), stars=card["stars"]),
        reply_markup=kb,
    )


@router.callback_query(F.data == "mkt:sell_cancel")
async def cb_market_sell_cancel(call: CallbackQuery, lang: str, state: FSMContext, i18n: I18n) -> None:
    await state.clear()
    await call.answer(i18n.t("common.cancelled", lang))
    await call.message.delete()


@router.callback_query(F.data.startswith("mkt:scurr:"))
async def cb_market_sell_currency(
    call: CallbackQuery,
    lang: str,
    state: FSMContext,
    i18n: I18n,
) -> None:
    parts = call.data.split(":")
    uc_id = int(parts[2])
    currency = parts[3]
    await state.set_state(MarketStates.waiting_price)
    await state.update_data(sell_uc_id=uc_id, sell_currency=currency)
    curr_lbl = i18n.t(f"common.{currency}", lang)
    await call.answer()
    await call.message.edit_text(i18n.t("marketplace.sell_enter_price", lang, curr=curr_lbl))


@router.message(MarketStates.waiting_price)
async def msg_market_sell_price(
    message: Message,
    user: Any,
    lang: str,
    state: FSMContext,
    repo: Repository,
    i18n: I18n,
) -> None:
    raw = (message.text or "").strip().replace(" ", "")
    if not raw.isdigit() or int(raw) <= 0:
        await message.answer(i18n.t("marketplace.sell_invalid_price", lang))
        return
    price = int(raw)
    data = await state.get_data()
    uc_id = int(data["sell_uc_id"])
    currency = str(data["sell_currency"])
    await state.clear()

    status, listing_id = await repo.create_market_listing(user["id"], uc_id, currency, price)
    if status == "in_deck":
        await message.answer(i18n.t("marketplace.sell_in_deck", lang))
        return
    if status != "ok" or listing_id is None:
        await message.answer(i18n.t("common.error_generic", lang))
        return

    comm = float(await repo.get_setting("marketplace_commission_pct", 5.0))
    curr_lbl = i18n.t(f"common.{currency}", lang)
    await message.answer(
        i18n.t(
            "marketplace.sell_created",
            lang,
            id=listing_id,
            price=format_number(price),
            curr=curr_lbl,
            comm=f"{comm:g}",
        )
    )
