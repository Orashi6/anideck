from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.states import AuctionStates
from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from utils.formatting import RARITY_EMOJI, escape_html, format_duration, format_number, format_stars
from utils.i18n import I18n

router = Router(name="auction")


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _build_auction_list(page: int, lang: str, p2repo: Phase2Repository, i18n: I18n) -> tuple[str, InlineKeyboardMarkup]:
    items, total = await p2repo.list_active_auctions(page=page, per_page=5)
    pages = max(1, math.ceil(total / 5))
    now = datetime.now(timezone.utc)
    rows: List[List[InlineKeyboardButton]] = []
    lines: List[str] = []
    for a in items:
        ends = a["ends_at"]
        if ends.tzinfo is None:
            ends = ends.replace(tzinfo=timezone.utc)
        rem = max(0, int((ends - now).total_seconds()))
        curr = i18n.t(f"common.{a['currency']}", lang)
        shown_bid = int(a["current_bid"]) if int(a["current_bid"]) > 0 else int(a["start_price"])
        r_lbl = i18n.t(f"rarity.{a['rarity']}", lang)
        lines.append(
            i18n.t(
                "auction.line",
                lang,
                id=a["id"],
                stars=a["stars"],
                name=escape_html(a["name"]),
                rarity=f"{RARITY_EMOJI.get(a['rarity'], '⚪')} {r_lbl}",
                bid=format_number(shown_bid),
                curr=curr,
                inc=format_number(a["min_increment"]),
                left=format_duration(rem, lang),
            )
        )
        rows.append([InlineKeyboardButton(text=f"🔨 #{a['id']} {a['name'][:18]} — {format_number(shown_bid)}", callback_data=f"auc:view:{a['id']}")])

    list_text = "\n\n".join(lines) if lines else i18n.t("auction.empty", lang)
    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton(text=i18n.t("common.prev", lang), callback_data=f"auc:list:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page}/{pages}", callback_data="noop"))
    if page < pages:
        nav.append(InlineKeyboardButton(text=i18n.t("common.next", lang), callback_data=f"auc:list:{page + 1}"))
    rows.append(nav)
    rows.append([InlineKeyboardButton(text=i18n.t("auction.btn_new", lang), callback_data="auc:new")])

    text = i18n.t("auction.title", lang, page=page, pages=pages, total=total, list_text=list_text)
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("auction"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.auction"))
async def cmd_auction(message: Message, lang: str, settings: Dict[str, Any], p2repo: Phase2Repository, i18n: I18n) -> None:
    if not bool(settings.get("auction_enabled", True)):
        await message.answer(i18n.t("common.feature_disabled", lang))
        return
    text, kb = await _build_auction_list(1, lang, p2repo, i18n)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("auc:list:"))
async def cb_auc_list(call: CallbackQuery, lang: str, p2repo: Phase2Repository, i18n: I18n) -> None:
    page = max(1, int(call.data.split(":")[2]))
    await call.answer()
    text, kb = await _build_auction_list(page, lang, p2repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("auc:view:"))
async def cb_auc_view(call: CallbackQuery, lang: str, p2repo: Phase2Repository, i18n: I18n) -> None:
    aid = int(call.data.split(":")[2])
    a = await p2repo.get_auction(aid)
    if a is None or a["status"] != "active":
        await call.answer(i18n.t("marketplace.buy_err_gone", lang), show_alert=True)
        return
    ends = a["ends_at"]
    if ends.tzinfo is None:
        ends = ends.replace(tzinfo=timezone.utc)
    rem = max(0, int((ends - datetime.now(timezone.utc)).total_seconds()))
    cur_bid = int(a["current_bid"])
    min_next = int(a["start_price"]) if cur_bid == 0 else cur_bid + int(a["min_increment"])
    curr = i18n.t(f"common.{a['currency']}", lang)
    r_lbl = i18n.t(f"rarity.{a['rarity']}", lang)
    text = i18n.t(
        "auction.detail",
        lang,
        id=a["id"],
        name=escape_html(a["name"]),
        anime=escape_html(a["anime_title"]),
        rarity=f"{RARITY_EMOJI.get(a['rarity'], '⚪')} {r_lbl}",
        stars_str=format_stars(a["stars"]),
        seller=escape_html(a["seller_name"]),
        leader=escape_html(a["leader_name"] or "-"),
        bid=format_number(cur_bid if cur_bid > 0 else a["start_price"]),
        curr=curr,
        min_next=format_number(min_next),
        left=format_duration(rem, lang),
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=i18n.t("auction.btn_bid", lang, min_next=format_number(min_next)), callback_data=f"auc:bid:{aid}")],
            [InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="auc:list:1")],
        ]
    )
    await call.answer()
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("auc:bid:"))
async def cb_auc_bid_prompt(call: CallbackQuery, lang: str, state: FSMContext, p2repo: Phase2Repository, i18n: I18n) -> None:
    aid = int(call.data.split(":")[2])
    a = await p2repo.get_auction(aid)
    if a is None or a["status"] != "active":
        await call.answer(i18n.t("marketplace.buy_err_gone", lang), show_alert=True)
        return
    min_next = int(a["start_price"]) if int(a["current_bid"]) == 0 else int(a["current_bid"]) + int(a["min_increment"])
    curr = i18n.t(f"common.{a['currency']}", lang)
    await state.set_state(AuctionStates.waiting_bid)
    await state.update_data(auction_id=aid)
    await call.answer()
    await call.message.answer(i18n.t("auction.enter_bid", lang, min_next=format_number(min_next), curr=curr))


@router.message(AuctionStates.waiting_bid)
async def msg_auc_bid(
    message: Message,
    bot: Bot,
    user: Any,
    lang: str,
    state: FSMContext,
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    raw = (message.text or "").strip().replace(" ", "")
    if not raw.isdigit() or int(raw) <= 0:
        await message.answer(i18n.t("marketplace.sell_invalid_price", lang))
        return
    amount = int(raw)
    data = await state.get_data()
    aid = int(data["auction_id"])
    await state.clear()

    st, res = await p2repo.place_bid(user["id"], aid, amount)
    if st == "too_low" and res:
        await message.answer(i18n.t("auction.too_low", lang, min_needed=format_number(res["min_needed"])))
        return
    if st == "own_auction":
        await message.answer(i18n.t("auction.own_err", lang))
        return
    if st == "insufficient_funds":
        await message.answer(i18n.t("auction.funds_err", lang))
        return
    if st != "ok" or res is None:
        await message.answer(i18n.t("marketplace.buy_err_gone", lang))
        return

    curr = i18n.t(f"common.{res['currency']}", lang)
    await message.answer(i18n.t("auction.bid_ok", lang, amount=format_number(amount), curr=curr))
    if res.get("prev_leader_id"):
        prev_u = await repo.get_user(res["prev_leader_id"])
        p_lang = prev_u["language"] if prev_u else "uz"
        p_curr = i18n.t(f"common.{res['currency']}", p_lang)
        try:
            await bot.send_message(
                res["prev_leader_id"],
                i18n.t("auction.outbid_notify", p_lang, id=aid, refund=format_number(res["prev_bid"]), curr=p_curr),
            )
        except Exception:
            return


@router.callback_query(F.data == "auc:new")
async def cb_auc_new(call: CallbackQuery, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    rows_all, _ = await repo.list_user_cards(user["id"], sort_by="rarity", page=1, per_page=40)
    eligible = [c for c in rows_all if c["rarity"] == "mythic" or int(c["stars"]) >= 4]
    if not eligible:
        await call.answer(i18n.t("auction.no_eligible", lang), show_alert=True)
        return
    kb_rows = [
        [InlineKeyboardButton(text=f"{RARITY_EMOJI[c['rarity']]} {c['name'][:18]} {c['stars']}⭐", callback_data=f"auc:curr:{c['id']}")]
        for c in eligible[:12]
    ]
    kb_rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="auc:list:1")])
    await call.answer()
    await call.message.edit_text(i18n.t("auction.choose_card", lang), reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))


@router.callback_query(F.data.startswith("auc:curr:"))
async def cb_auc_curr(call: CallbackQuery, lang: str, i18n: I18n) -> None:
    uc_id = int(call.data.split(":")[2])
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=i18n.t("marketplace.btn_coins", lang), callback_data=f"auc:start:{uc_id}:coins"),
                InlineKeyboardButton(text=i18n.t("marketplace.btn_gems", lang), callback_data=f"auc:start:{uc_id}:gems"),
            ],
            [InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="auc:list:1")],
        ]
    )
    await call.answer()
    await call.message.edit_text(i18n.t("auction.choose_curr", lang), reply_markup=kb)


@router.callback_query(F.data.startswith("auc:start:"))
async def cb_auc_start_prompt(call: CallbackQuery, lang: str, state: FSMContext, i18n: I18n) -> None:
    parts = call.data.split(":")
    await state.set_state(AuctionStates.waiting_start_price)
    await state.update_data(auc_uc_id=int(parts[2]), auc_currency=parts[3])
    await call.answer()
    await call.message.edit_text(i18n.t("auction.enter_start", lang))


@router.message(AuctionStates.waiting_start_price)
async def msg_auc_create(
    message: Message,
    user: Any,
    lang: str,
    state: FSMContext,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    parts = (message.text or "").strip().split()
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        await message.answer(i18n.t("marketplace.sell_invalid_price", lang))
        return
    start_price, min_inc = int(parts[0]), int(parts[1])
    data = await state.get_data()
    await state.clear()
    st, aid = await p2repo.create_auction(user["id"], int(data["auc_uc_id"]), str(data["auc_currency"]), start_price, min_inc, duration_hours=24)
    if st != "ok" or aid is None:
        await message.answer(i18n.t("common.error_generic", lang))
        return
    curr = i18n.t(f"common.{data['auc_currency']}", lang)
    await message.answer(i18n.t("auction.created", lang, id=aid, start=format_number(start_price), curr=curr, inc=format_number(min_inc)))
