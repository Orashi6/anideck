from __future__ import annotations

from typing import Any, Dict, List

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.states import TradeStates
from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from utils.formatting import RARITY_EMOJI, escape_html
from utils.i18n import I18n

router = Router(name="trade")


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _render_trade(trade_id: int, viewer_id: int, lang: str, p2repo: Phase2Repository, i18n: I18n) -> tuple[str, InlineKeyboardMarkup]:
    t = await p2repo.get_trade(trade_id)
    if t is None:
        return i18n.t("common.error_generic", lang), InlineKeyboardMarkup(inline_keyboard=[])
    init_card = f"{t['init_stars']}⭐ {escape_html(t['init_card_name'])}" if t["init_card_name"] else i18n.t("common.empty", lang)
    part_card = f"{t['part_stars']}⭐ {escape_html(t['part_card_name'])}" if t["part_card_name"] else i18n.t("common.empty", lang)
    text = i18n.t(
        "trade.view",
        lang,
        id=t["id"],
        rev=t["revision"],
        init_name=escape_html(t["init_name"]),
        init_ok="✅" if t["init_confirmed"] else "⏳",
        init_card=init_card,
        init_coins=t["init_coins"],
        init_gems=t["init_gems"],
        part_name=escape_html(t["part_name"]),
        part_ok="✅" if t["part_confirmed"] else "⏳",
        part_card=part_card,
        part_coins=t["part_coins"],
        part_gems=t["part_gems"],
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=i18n.t("trade.btn_pick_card", lang), callback_data=f"trd:card:{trade_id}"),
                InlineKeyboardButton(text=i18n.t("trade.btn_refresh", lang), callback_data=f"trd:view:{trade_id}"),
            ],
            [
                InlineKeyboardButton(text=i18n.t("trade.btn_set_coins", lang), callback_data=f"trd:coins:{trade_id}"),
                InlineKeyboardButton(text=i18n.t("trade.btn_set_gems", lang), callback_data=f"trd:gems:{trade_id}"),
            ],
            [
                InlineKeyboardButton(text=i18n.t("trade.btn_confirm", lang), callback_data=f"trd:ok:{trade_id}"),
                InlineKeyboardButton(text=i18n.t("trade.btn_cancel", lang), callback_data=f"trd:cancel:{trade_id}"),
            ],
        ]
    )
    return text, kb


@router.message(Command("trade"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.trade"))
async def cmd_trade(
    message: Message,
    bot: Bot,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
    command: CommandObject | None = None,
) -> None:
    if not bool(settings.get("trade_enabled", True)):
        await message.answer(i18n.t("common.feature_disabled", lang))
        return

    arg = (command.args or "").strip() if command else ""
    if arg:
        partner = await repo.find_user_by_identifier(arg)
        if partner is None:
            await message.answer(i18n.t("trade.partner_not_found", lang))
            return
        status, tid = await p2repo.create_trade(user["id"], partner["id"])
        if status == "self_trade":
            await message.answer(i18n.t("trade.self_err", lang))
            return
        if status != "ok" or tid is None:
            await message.answer(i18n.t("common.error_generic", lang))
            return
        text, kb = await _render_trade(tid, user["id"], lang, p2repo, i18n)
        await message.answer(text, reply_markup=kb)
        p_text, p_kb = await _render_trade(tid, partner["id"], partner["language"], p2repo, i18n)
        try:
            await bot.send_message(partner["id"], p_text, reply_markup=p_kb)
        except Exception:
            return
        return

    trades = await p2repo.list_user_trades(user["id"])
    rows: List[List[InlineKeyboardButton]] = []
    if trades:
        lines = []
        for t in trades:
            lines.append(f"#{t['id']} — {escape_html(t['init_name'])} ↔ {escape_html(t['part_name'])}")
            rows.append([InlineKeyboardButton(text=f"Trade #{t['id']}", callback_data=f"trd:view:{t['id']}")])
        list_text = "\n".join(lines)
    else:
        list_text = i18n.t("trade.empty", lang)
    await message.answer(
        i18n.t("trade.title", lang, list_text=list_text),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None,
    )


@router.callback_query(F.data == "trd:menu")
async def cb_trade_menu(call: CallbackQuery, user: Any, lang: str, settings: Dict[str, Any], p2repo: Phase2Repository, i18n: I18n) -> None:
    if not bool(settings.get("trade_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    await call.answer()
    trades = await p2repo.list_user_trades(user["id"])
    rows: List[List[InlineKeyboardButton]] = []
    if trades:
        lines = []
        for t in trades:
            lines.append(f"#{t['id']} — {escape_html(t['init_name'])} ↔ {escape_html(t['part_name'])}")
            rows.append([InlineKeyboardButton(text=f"Trade #{t['id']}", callback_data=f"trd:view:{t['id']}")])
        list_text = "\n".join(lines)
    else:
        list_text = i18n.t("trade.empty", lang)
    await call.message.answer(
        i18n.t("trade.title", lang, list_text=list_text),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None,
    )


@router.callback_query(F.data.startswith("trd:view:"))
async def cb_trade_view(call: CallbackQuery, user: Any, lang: str, p2repo: Phase2Repository, i18n: I18n) -> None:
    tid = int(call.data.split(":")[2])
    await call.answer()
    text, kb = await _render_trade(tid, user["id"], lang, p2repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("trd:card:"))
async def cb_trade_pick_card(call: CallbackQuery, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    tid = int(call.data.split(":")[2])
    cards, _ = await repo.list_user_cards(user["id"], sort_by="power", page=1, per_page=10)
    rows = [
        [InlineKeyboardButton(text=f"{RARITY_EMOJI[c['rarity']]} {c['name'][:18]} {c['stars']}⭐", callback_data=f"trd:setc:{tid}:{c['id']}")]
        for c in cards
    ]
    rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data=f"trd:view:{tid}")])
    await call.answer()
    await call.message.edit_text(i18n.t("trade.choose_card", lang), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("trd:setc:"))
async def cb_trade_set_card(call: CallbackQuery, user: Any, lang: str, p2repo: Phase2Repository, i18n: I18n) -> None:
    parts = call.data.split(":")
    tid, uc_id = int(parts[2]), int(parts[3])
    st = await p2repo.update_trade_offer(tid, user["id"], user_card_id=uc_id)
    if st == "in_deck":
        await call.answer(i18n.t("trade.in_deck_err", lang), show_alert=True)
        return
    if st != "ok":
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    await call.answer(i18n.t("trade.offer_updated", lang), show_alert=True)
    text, kb = await _render_trade(tid, user["id"], lang, p2repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("trd:coins:"))
async def cb_trade_coins_prompt(call: CallbackQuery, lang: str, state: FSMContext, i18n: I18n) -> None:
    tid = int(call.data.split(":")[2])
    await state.set_state(TradeStates.waiting_coins)
    await state.update_data(trade_id=tid)
    await call.answer()
    await call.message.answer(i18n.t("trade.enter_coins", lang))


@router.message(TradeStates.waiting_coins)
async def msg_trade_coins(message: Message, user: Any, lang: str, state: FSMContext, p2repo: Phase2Repository, i18n: I18n) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(i18n.t("marketplace.sell_invalid_price", lang))
        return
    data = await state.get_data()
    tid = int(data["trade_id"])
    await state.clear()
    await p2repo.update_trade_offer(tid, user["id"], coins=int(raw))
    text, kb = await _render_trade(tid, user["id"], lang, p2repo, i18n)
    await message.answer(i18n.t("trade.offer_updated", lang) + "\n\n" + text, reply_markup=kb)


@router.callback_query(F.data.startswith("trd:gems:"))
async def cb_trade_gems_prompt(call: CallbackQuery, lang: str, state: FSMContext, i18n: I18n) -> None:
    tid = int(call.data.split(":")[2])
    await state.set_state(TradeStates.waiting_gems)
    await state.update_data(trade_id=tid)
    await call.answer()
    await call.message.answer(i18n.t("trade.enter_gems", lang))


@router.message(TradeStates.waiting_gems)
async def msg_trade_gems(message: Message, user: Any, lang: str, state: FSMContext, p2repo: Phase2Repository, i18n: I18n) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer(i18n.t("marketplace.sell_invalid_price", lang))
        return
    data = await state.get_data()
    tid = int(data["trade_id"])
    await state.clear()
    await p2repo.update_trade_offer(tid, user["id"], gems=int(raw))
    text, kb = await _render_trade(tid, user["id"], lang, p2repo, i18n)
    await message.answer(i18n.t("trade.offer_updated", lang) + "\n\n" + text, reply_markup=kb)


@router.callback_query(F.data.startswith("trd:ok:"))
async def cb_trade_confirm(call: CallbackQuery, bot: Bot, user: Any, lang: str, p2repo: Phase2Repository, i18n: I18n) -> None:
    tid = int(call.data.split(":")[2])
    st, res = await p2repo.confirm_trade(tid, user["id"])
    if st in ("init_insufficient", "part_insufficient", "card_missing"):
        await call.answer(i18n.t("trade.insufficient_err", lang), show_alert=True)
        return
    if st == "waiting":
        await call.answer(i18n.t("trade.waiting_partner", lang), show_alert=True)
        text, kb = await _render_trade(tid, user["id"], lang, p2repo, i18n)
        await call.message.edit_text(text, reply_markup=kb)
        return
    if st == "completed" and res:
        await call.answer("🎉!", show_alert=True)
        await call.message.edit_text(i18n.t("trade.completed", lang, id=tid))
        other_id = res["partner_id"] if res["initiator_id"] == user["id"] else res["initiator_id"]
        try:
            await bot.send_message(other_id, i18n.t("trade.completed", lang, id=tid))
        except Exception:
            return
        return
    await call.answer(i18n.t("common.error_generic", lang), show_alert=True)


@router.callback_query(F.data.startswith("trd:cancel:"))
async def cb_trade_cancel(call: CallbackQuery, user: Any, lang: str, p2repo: Phase2Repository, i18n: I18n) -> None:
    tid = int(call.data.split(":")[2])
    st = await p2repo.cancel_trade(tid, user["id"])
    if st != "ok":
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    await call.answer()
    await call.message.edit_text(i18n.t("trade.cancelled", lang, id=tid))
