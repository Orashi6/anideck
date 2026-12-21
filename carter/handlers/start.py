from __future__ import annotations

from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.keyboards import activity_hub_kb, battles_hub_kb, language_kb, main_menu_kb, trade_hub_kb
from config import Config, PROFILE_FRAMES
from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from services.card_renderer import CardRenderer
from utils.formatting import escape_html, format_number
from utils.i18n import I18n

router = Router(name="start")

_BOT_USERNAME_CACHE: str = ""


async def _get_bot_username(bot: Bot) -> str:
    global _BOT_USERNAME_CACHE
    if not _BOT_USERNAME_CACHE:
        me = await bot.get_me()
        _BOT_USERNAME_CACHE = me.username or ""
    return _BOT_USERNAME_CACHE


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    bot: Bot,
    user: Any,
    is_new_user: bool,
    lang: str,
    repo: Repository,
    i18n: I18n,
    config: Config,
) -> None:
    # Handle referral deep link: /start ref_<user_id>
    ref_arg = (command.args or "").strip()
    if is_new_user and ref_arg.startswith("ref_"):
        raw_id = ref_arg[4:]
        if raw_id.isdigit():
            referrer_id = int(raw_id)
            applied = await repo.apply_referral(
                referrer_id=referrer_id,
                referee_id=user["id"],
                bonus_coins=config.referral_bonus_coins,
                bonus_spins=config.referral_bonus_spins,
            )
            if applied:
                await message.answer(
                    i18n.t(
                        "start.referral_bonus",
                        lang,
                        coins=config.referral_bonus_coins,
                        spins=config.referral_bonus_spins,
                    )
                )
                referrer = await repo.get_user(referrer_id)
                if referrer:
                    try:
                        await bot.send_message(
                            referrer_id,
                            i18n.t(
                                "start.referral_notify_referrer",
                                referrer["language"],
                                name=escape_html(user["first_name"]),
                                coins=config.referral_bonus_coins,
                                spins=config.referral_bonus_spins,
                            ),
                        )
                    except Exception:
                        pass

    if is_new_user:
        await message.answer(
            i18n.t("start.choose_language", lang),
            reply_markup=language_kb(i18n, lang),
        )
        return

    refreshed = await repo.get_user(user["id"]) or user
    await message.answer(
        i18n.t(
            "start.welcome",
            lang,
            name=escape_html(refreshed["first_name"]),
            coins=format_number(refreshed["coins"]),
            gems=format_number(refreshed["gems"]),
        ),
        reply_markup=main_menu_kb(i18n, lang),
    )


@router.callback_query(F.data.startswith("lang:"))
async def cb_set_language(
    call: CallbackQuery,
    user: Any,
    repo: Repository,
    i18n: I18n,
) -> None:
    new_lang = call.data.split(":", 1)[1]
    if new_lang not in ("uz", "ru"):
        new_lang = "uz"
    await repo.set_user_language(user["id"], new_lang)
    await call.answer(i18n.t("start.language_updated", new_lang))
    try:
        await call.message.delete()
    except Exception:
        pass
    refreshed = await repo.get_user(user["id"]) or user
    await call.message.answer(
        i18n.t(
            "start.welcome",
            new_lang,
            name=escape_html(refreshed["first_name"]),
            coins=format_number(refreshed["coins"]),
            gems=format_number(refreshed["gems"]),
        ),
        reply_markup=main_menu_kb(i18n, new_lang),
    )


@router.message(Command("profile"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.profile"))
async def show_profile(
    message: Message,
    bot: Bot,
    user: Any,
    lang: str,
    is_admin: bool,
    repo: Repository,
    p2repo: Phase2Repository,
    renderer: CardRenderer,
    i18n: I18n,
) -> None:
    from aiogram.types import BufferedInputFile

    fresh = await repo.get_user(user["id"]) or user
    counts = await repo.get_user_summary_counts(fresh["id"])
    tower = await p2repo.get_tower_progress(fresh["id"])
    strongest = await p2repo.get_strongest_user_card(fresh["id"])
    col_pct = await p2repo.get_user_unique_catalog_pct(fresh["id"])
    pity_max = int(await repo.get_setting("pity_threshold", 30))
    is_vip = await repo.is_user_vip(fresh)
    if is_vip and fresh["vip_until"]:
        vip_status = i18n.t("common.vip_active", lang, until=fresh["vip_until"].strftime("%Y-%m-%d %H:%M UTC"))
    else:
        vip_status = i18n.t("common.vip_inactive", lang)

    active_title_code = fresh["active_title"]
    title_label = i18n.t(f"achievements.t_{active_title_code}", lang) if active_title_code else ""
    frame_meta = PROFILE_FRAMES.get(fresh["active_frame"] or "default", PROFILE_FRAMES["default"])

    bot_username = await _get_bot_username(bot)
    ref_link = f"https://t.me/{bot_username}?start=ref_{fresh['id']}"

    png = await renderer.render_profile_card(
        name=fresh["first_name"] or "Player",
        title=title_label,
        elo=int(fresh["elo"]),
        tower_floor=int(tower["highest_floor"]),
        collection_pct=col_pct,
        unique_cards=counts["unique_cards"],
        coins=int(fresh["coins"]),
        gems=int(fresh["gems"]),
        deck_power=counts["deck_power"],
        strongest_card=strongest,
        frame_color=frame_meta["color"],  # type: ignore[arg-type]
        frame_glow=frame_meta["glow"],  # type: ignore[arg-type]
        is_vip=is_vip,
    )

    text = i18n.t(
        "profile.title",
        lang,
        name=escape_html(fresh["first_name"]),
        user_id=fresh["id"],
        vip_status=vip_status,
        coins=format_number(fresh["coins"]),
        gems=format_number(fresh["gems"]),
        bonus_spins=fresh["free_spins_bonus"],
        elo=fresh["elo"],
        wins_pve=fresh["wins_pve"],
        losses_pve=fresh["losses_pve"],
        wins_pvp=fresh["wins_pvp"],
        losses_pvp=fresh["losses_pvp"],
        unique_cards=counts["unique_cards"],
        total_copies=counts["total_copies"],
        deck_power=format_number(counts["deck_power"]),
        chests=fresh["chests_opened"],
        pity=fresh["pity_counter"],
        pity_max=pity_max,
        streak=fresh["streak_count"],
        referrals=fresh["referrals_count"],
        ref_link=ref_link,
    )
    share_url = f"https://t.me/share/url?url={ref_link}"
    kb_rows = [
        [
            InlineKeyboardButton(text=i18n.t("profile.btn_achievements", lang), callback_data="ach:menu"),
            InlineKeyboardButton(text=i18n.t("profile.btn_frames", lang), callback_data="ach:frames"),
        ],
        [
            InlineKeyboardButton(text=i18n.t("profile.btn_settings", lang), callback_data="settings:menu"),
            InlineKeyboardButton(text=i18n.t("profile.btn_share_ref", lang), url=share_url),
        ],
    ]
    if is_admin:
        kb_rows.append([InlineKeyboardButton(text=i18n.t("menu.admin_btn", lang), callback_data="adm:main")])
    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    await message.answer_photo(
        photo=BufferedInputFile(png, filename="profile.png"),
        caption=text,
        reply_markup=kb,
    )


@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.battles_hub"))
async def show_battles_hub(message: Message, lang: str, i18n: I18n) -> None:
    await message.answer(i18n.t("hub.battles", lang), reply_markup=battles_hub_kb(i18n, lang))


@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.trade_hub"))
async def show_trade_hub(message: Message, lang: str, i18n: I18n) -> None:
    await message.answer(i18n.t("hub.trade", lang), reply_markup=trade_hub_kb(i18n, lang))


@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.activity_hub"))
async def show_activity_hub(message: Message, lang: str, i18n: I18n) -> None:
    await message.answer(i18n.t("hub.activity", lang), reply_markup=activity_hub_kb(i18n, lang))


@router.callback_query(F.data == "settings:menu")
async def cb_settings(call: CallbackQuery, lang: str, i18n: I18n) -> None:
    await call.answer()
    await call.message.answer(
        i18n.t("profile.settings_title", lang),
        reply_markup=language_kb(i18n, lang),
    )


@router.message(Command("settings"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.settings"))
async def show_settings(message: Message, lang: str, i18n: I18n) -> None:
    await message.answer(
        i18n.t("profile.settings_title", lang),
        reply_markup=language_kb(i18n, lang),
    )


@router.callback_query(F.data == "noop")
async def cb_noop(call: CallbackQuery) -> None:
    await call.answer()
