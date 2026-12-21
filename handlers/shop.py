from __future__ import annotations

import logging
from typing import Any, Dict

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, CallbackQuery, LabeledPrice, Message, PreCheckoutQuery

from bot.keyboards import shop_kb
from config import SHOP_PRODUCTS
from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from services.card_renderer import CardRenderer
from services.gacha import GachaService
from utils.formatting import ELEMENT_EMOJI, RARITY_EMOJI, escape_html, format_number, format_stars
from utils.i18n import I18n

logger = logging.getLogger(__name__)
router = Router(name="shop")


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _build_shop_text(user_id: int, lang: str, repo: Repository, i18n: I18n) -> str:
    fresh = await repo.get_user(user_id)
    is_vip = await repo.is_user_vip(fresh)
    vip_status = (
        i18n.t("common.vip_active", lang, until=fresh["vip_until"].strftime("%Y-%m-%d %H:%M UTC"))
        if is_vip and fresh["vip_until"]
        else i18n.t("common.vip_inactive", lang)
    )
    return i18n.t("shop.title", lang, gems=format_number(fresh["gems"]), vip_status=vip_status)


@router.message(Command("shop"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.shop"))
async def cmd_shop(
    message: Message,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("stars_enabled", True)):
        await message.answer(i18n.t("common.feature_disabled", lang))
        return
    text = await _build_shop_text(user["id"], lang, repo, i18n)
    await message.answer(text, reply_markup=shop_kb(i18n, lang))


@router.callback_query(F.data == "shop:menu")
async def cb_shop_menu(
    call: CallbackQuery,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("stars_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    await call.answer()
    text = await _build_shop_text(user["id"], lang, repo, i18n)
    await call.message.answer(text, reply_markup=shop_kb(i18n, lang))


@router.callback_query(F.data.startswith("shop:buy:"))
async def cb_shop_buy(
    call: CallbackQuery,
    bot: Bot,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    i18n: I18n,
) -> None:
    if not bool(settings.get("stars_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    product_id = call.data.split(":", 2)[2]
    product = SHOP_PRODUCTS.get(product_id)
    if product is None:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return

    await call.answer()
    title = i18n.t(product.title_key, lang)
    description = i18n.t(product.desc_key, lang)
    prices = [LabeledPrice(label=title, amount=product.stars)]
    payload = f"stars:{product.product_id}:{user['id']}"

    await bot.send_invoice(
        chat_id=call.message.chat.id,
        title=title,
        description=description,
        payload=payload,
        provider_token="",  # Empty string is required for Telegram Stars (XTR)
        currency="XTR",
        prices=prices,
    )


@router.pre_checkout_query()
async def on_pre_checkout(
    pre_checkout_query: PreCheckoutQuery,
    lang: str,
    settings: Dict[str, Any],
    i18n: I18n,
) -> None:
    if not bool(settings.get("stars_enabled", True)):
        await pre_checkout_query.answer(ok=False, error_message=i18n.t("common.feature_disabled", lang))
        return
    parts = (pre_checkout_query.invoice_payload or "").split(":")
    if len(parts) != 3 or parts[0] != "stars" or parts[1] not in SHOP_PRODUCTS:
        await pre_checkout_query.answer(ok=False, error_message=i18n.t("common.error_generic", lang))
        return
    await pre_checkout_query.answer(ok=True)


@router.message(F.successful_payment)
async def on_successful_payment(
    message: Message,
    user: Any,
    lang: str,
    repo: Repository,
    p2repo: Phase2Repository,
    gacha: GachaService,
    renderer: CardRenderer,
    i18n: I18n,
) -> None:
    payment = message.successful_payment
    if payment is None:
        return
    payload = payment.invoice_payload or ""
    parts = payload.split(":")
    if len(parts) != 3 or parts[0] != "stars":
        logger.warning("Unexpected payment payload: %s", payload)
        return
    product_id = parts[1]
    product = SHOP_PRODUCTS.get(product_id)
    if product is None:
        logger.warning("Unknown product_id in payment: %s", product_id)
        return

    inserted = await repo.record_payment(
        user_id=user["id"],
        product_id=product.product_id,
        amount_stars=int(payment.total_amount),
        telegram_payment_charge_id=payment.telegram_payment_charge_id,
        provider_payment_charge_id=payment.provider_payment_charge_id,
        payload=payload,
    )
    if not inserted:
        logger.info("Duplicate payment ignored: %s", payment.telegram_payment_charge_id)
        return

    item_title = i18n.t(product.title_key, lang)
    await message.answer(
        i18n.t("shop.payment_success", lang, item=item_title, stars=payment.total_amount)
    )

    if product.kind == "gems":
        await repo.adjust_currency(user["id"], gems_delta=product.amount)
    elif product.kind == "vip":
        await repo.grant_vip_days(user["id"], product.amount)
    elif product.kind == "battle_pass":
        await p2repo.unlock_bp_premium(user["id"])
    elif product.kind == "premium_chest":
        stars_each = max(1, int(payment.total_amount // max(1, product.amount)))
        for idx in range(1, product.amount + 1):
            status, res = await gacha.open_chest(
                user["id"],
                "premium",
                from_stars=True,
                stars_paid=stars_each,
            )
            if status != "ok" or res is None:
                # Refund gems equivalent if catalog is empty
                await repo.adjust_currency(user["id"], gems_delta=40)
                await message.answer(i18n.t("common.no_cards_in_catalog", lang))
                break
            card = res["card"]
            r_lbl = i18n.t(f"rarity.{card['rarity']}", lang)
            e_lbl = i18n.t(f"element.{card['element']}", lang)
            c_lbl = i18n.t(f"class.{card['char_class']}", lang)
            png = await renderer.render_card(card, r_lbl, e_lbl, c_lbl)
            caption = i18n.t(
                "shop.payment_chest_result",
                lang,
                idx=idx,
                name=escape_html(card["name"]),
                rarity=f"{RARITY_EMOJI.get(card['rarity'], '⚪')} {r_lbl} {format_stars(card['stars'])}",
            ) + f"\n{ELEMENT_EMOJI.get(card['element'], '✨')} {e_lbl} | 💥 {card['power']}"
            await message.answer_photo(photo=BufferedInputFile(png, filename="premium_card.png"), caption=caption)
