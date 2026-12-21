from __future__ import annotations

import asyncio
from typing import Any, Dict

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot.keyboards import gacha_menu_kb, gacha_result_kb
from config import BP_XP_SOURCES, RARITY_ORDER
from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from services.card_renderer import CardRenderer
from services.gacha import GachaService
from services.quests import DAILY_QUEST_DEFS
from utils.formatting import ELEMENT_EMOJI, RARITY_EMOJI, escape_html, format_duration, format_number, format_stars
from utils.i18n import I18n

router = Router(name="gacha")


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _build_gacha_menu(
    user_id: int,
    lang: str,
    repo: Repository,
    p2repo: Phase2Repository,
    gacha: GachaService,
    i18n: I18n,
    settings: Dict[str, Any] | None = None,
) -> tuple[str, Any]:
    from aiogram.types import InlineKeyboardButton

    fresh = await repo.get_user(user_id)
    drop_rates = await repo.get_drop_rates()
    total_rate = sum(drop_rates.values()) or 100.0
    rate_lines = []
    for r in RARITY_ORDER:
        pct = (drop_rates.get(r, 0.0) / total_rate) * 100.0
        rate_lines.append(f"{RARITY_EMOJI.get(r, '⚪')} {i18n.t(f'rarity.{r}', lang)}: <b>{pct:.1f}%</b>")

    remaining = await gacha.get_free_spin_remaining_seconds(fresh)
    free_status = (
        i18n.t("gacha.free_ready", lang)
        if remaining == 0
        else i18n.t("gacha.free_wait", lang, time=format_duration(remaining, lang))
    )
    pity_max = int(await repo.get_setting("pity_threshold", 30))
    std_price = int(await repo.get_setting("standard_chest_coins", 250))
    prem_price = int(await repo.get_setting("premium_chest_gems", 40))

    text = i18n.t(
        "gacha.menu_title",
        lang,
        coins=format_number(fresh["coins"]),
        gems=format_number(fresh["gems"]),
        bonus_spins=fresh["free_spins_bonus"],
        free_status=free_status,
        pity=fresh["pity_counter"],
        pity_max=pity_max,
        rates="\n".join(rate_lines),
    )
    kb = gacha_menu_kb(i18n, lang, std_price=std_price, prem_price=prem_price)

    if settings is None or bool(settings.get("banners_enabled", True)):
        banner = await p2repo.get_active_banner()
        if banner:
            text += "\n\n" + i18n.t(
                "gacha.banner_active",
                lang,
                title=escape_html(banner["title"]),
                anime=escape_html(banner["anime_title"]),
                mult=f"{float(banner['rate_multiplier']):g}",
                ends=banner["ends_at"].strftime("%Y-%m-%d %H:%M UTC"),
            )
            kb.inline_keyboard.insert(
                0,
                [
                    InlineKeyboardButton(
                        text=i18n.t("gacha.btn_banner", lang, title=banner["title"][:20], price=banner["cost_gems"]),
                        callback_data="gacha:open:banner",
                    )
                ],
            )
    return text, kb


@router.message(Command("chests"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.chests"))
async def cmd_gacha_menu(
    message: Message,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    p2repo: Phase2Repository,
    gacha: GachaService,
    i18n: I18n,
) -> None:
    if not bool(settings.get("gacha_enabled", True)):
        await message.answer(i18n.t("common.feature_disabled", lang))
        return
    text, kb = await _build_gacha_menu(user["id"], lang, repo, p2repo, gacha, i18n, settings)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "gacha:menu")
async def cb_gacha_menu(
    call: CallbackQuery,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    p2repo: Phase2Repository,
    gacha: GachaService,
    i18n: I18n,
) -> None:
    if not bool(settings.get("gacha_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    await call.answer()
    text, kb = await _build_gacha_menu(user["id"], lang, repo, p2repo, gacha, i18n, settings)
    if call.message.photo:
        await call.message.answer(text, reply_markup=kb)
    else:
        await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("gacha:open:"))
async def cb_open_chest(
    call: CallbackQuery,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    p2repo: Phase2Repository,
    gacha: GachaService,
    renderer: CardRenderer,
    i18n: I18n,
) -> None:
    if not bool(settings.get("gacha_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return

    chest_type = call.data.split(":", 2)[2]
    if chest_type == "banner":
        if not bool(settings.get("banners_enabled", True)):
            await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
            return
        banner = await p2repo.get_active_banner()
        if banner is None:
            await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
            return
        status, payload = await gacha.open_banner_chest(user["id"], banner, p2repo)
    else:
        status, payload = await gacha.open_chest(user["id"], chest_type)

    if status == "empty_catalog":
        await call.answer(i18n.t("common.no_cards_in_catalog", lang), show_alert=True)
        return
    if status == "cooldown":
        rem = format_duration(payload["remaining"], lang)
        await call.answer(i18n.t("gacha.err_free_cooldown", lang, time=rem), show_alert=True)
        return
    if status == "insufficient_coins":
        await call.answer(i18n.t("gacha.err_not_enough_coins", lang, need=format_number(payload["need"])), show_alert=True)
        return
    if status == "insufficient_gems":
        await call.answer(i18n.t("gacha.err_not_enough_gems", lang, need=format_number(payload["need"])), show_alert=True)
        return
    if status != "ok" or payload is None:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return

    await call.answer()

    # Update daily quest progress & Battle Pass XP
    await repo.ensure_daily_quests(user["id"], DAILY_QUEST_DEFS)
    await repo.increment_quest(user["id"], "open_chests", 1)
    await p2repo.add_bp_xp(user["id"], BP_XP_SOURCES["chest"])

    # Short opening animation message
    anim_msg = await call.message.answer(i18n.t("gacha.anim_1", lang))
    for frame in ("gacha.anim_2", "gacha.anim_3", "gacha.anim_4"):
        await asyncio.sleep(0.45)
        try:
            await anim_msg.edit_text(i18n.t(frame, lang))
        except Exception:
            break

    card = payload["card"]
    rarity_lbl = i18n.t(f"rarity.{card['rarity']}", lang)
    el_lbl = i18n.t(f"element.{card['element']}", lang)
    cls_lbl = i18n.t(f"class.{card['char_class']}", lang)

    png_bytes = await renderer.render_card(card, rarity_lbl, el_lbl, cls_lbl)

    badge = i18n.t("gacha.badge_pity", lang) if payload["was_pity"] else i18n.t("gacha.badge_new", lang)
    dup_status = (
        i18n.t("gacha.status_dup", lang, qty=card["quantity"])
        if payload["is_duplicate"]
        else i18n.t("gacha.status_new", lang)
    )
    caption = i18n.t(
        "gacha.result_caption",
        lang,
        badge=badge,
        name=escape_html(card["name"]),
        anime=escape_html(card["anime_title"]),
        rarity=f"{RARITY_EMOJI.get(card['rarity'], '⚪')} {rarity_lbl}",
        stars_str=format_stars(card["stars"]),
        element_emoji=ELEMENT_EMOJI.get(card["element"], "✨"),
        element=el_lbl,
        char_class=cls_lbl,
        hp=card["hp"],
        atk=card["atk"],
        def_=card["def"],
        spd=card["spd"],
        power=card["power"],
        dup_status=dup_status,
        pity=payload["pity_counter"],
        pity_max=payload["pity_threshold"],
    )

    try:
        await anim_msg.delete()
    except Exception:
        pass

    await call.message.answer_photo(
        photo=BufferedInputFile(png_bytes, filename="card.png"),
        caption=caption,
        reply_markup=gacha_result_kb(i18n, lang, chest_type),
    )
