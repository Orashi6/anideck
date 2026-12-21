from __future__ import annotations

import json
from typing import Any, Dict, List

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.repositories import Repository
from database.repositories_phase2 import Phase2Repository
from services.phase2 import ACHIEVEMENT_BY_CODE, ACHIEVEMENT_DEFS
from utils.i18n import I18n

router = Router(name="achievements")


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _build_ach_view(user_id: int, lang: str, repo: Repository, p2repo: Phase2Repository, i18n: I18n) -> tuple[str, InlineKeyboardMarkup]:
    fresh = await repo.get_user(user_id)
    metrics = await p2repo.get_achievement_metrics(user_id)
    records = await p2repo.get_user_achievements(user_id)

    active_title_code = fresh["active_title"]
    active_title = i18n.t(f"achievements.t_{active_title_code}", lang) if active_title_code else "-"

    lines: List[str] = []
    rows: List[List[InlineKeyboardButton]] = []
    for ach in ACHIEVEMENT_DEFS:
        code = ach["code"]
        prog = min(int(ach["target"]), int(metrics.get(ach["metric"], 0)))
        claimed = bool((records.get(code) or {}).get("claimed", False))
        done = prog >= ach["target"]
        icon = "✅" if claimed else ("🎁" if done else "▫️")
        name = i18n.t(ach["name_key"], lang)
        title = i18n.t(ach["title_key"], lang)
        lines.append(
            i18n.t(
                "achievements.row",
                lang,
                icon=icon,
                name=name,
                progress=prog,
                target=ach["target"],
                title=title,
                gems=ach["reward_gems"],
            )
        )
        if done and not claimed:
            rows.append([InlineKeyboardButton(text=i18n.t("achievements.btn_claim", lang, name=name), callback_data=f"ach:claim:{code}")])
        elif claimed:
            rows.append([InlineKeyboardButton(text=i18n.t("achievements.btn_equip", lang, title=title), callback_data=f"ach:title:{code}")])

    rows.append([InlineKeyboardButton(text=i18n.t("profile.btn_frames", lang), callback_data="ach:frames")])
    text = i18n.t("achievements.title", lang, active_title=active_title, rows="\n".join(lines))
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("achievements"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.achievements"))
async def cmd_achievements(
    message: Message,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("achievements_enabled", True)):
        await message.answer(i18n.t("common.feature_disabled", lang))
        return
    text, kb = await _build_ach_view(user["id"], lang, repo, p2repo, i18n)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "ach:menu")
async def cb_ach_menu(
    call: CallbackQuery,
    user: Any,
    lang: str,
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    await call.answer()
    text, kb = await _build_ach_view(user["id"], lang, repo, p2repo, i18n)
    if call.message.photo:
        await call.message.answer(text, reply_markup=kb)
    else:
        await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("ach:claim:"))
async def cb_ach_claim(
    call: CallbackQuery,
    user: Any,
    lang: str,
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    code = call.data.split(":")[2]
    ach = ACHIEVEMENT_BY_CODE.get(code)
    if ach is None:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    metrics = await p2repo.get_achievement_metrics(user["id"])
    if int(metrics.get(ach["metric"], 0)) < int(ach["target"]):
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    st = await p2repo.claim_achievement(user["id"], code, int(ach["reward_gems"]), ach.get("frame"))
    if st != "ok":
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    await p2repo.set_active_title(user["id"], code)
    title = i18n.t(ach["title_key"], lang)
    await call.answer(i18n.t("achievements.claimed", lang, gems=ach["reward_gems"], title=title), show_alert=True)
    text, kb = await _build_ach_view(user["id"], lang, repo, p2repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("ach:title:"))
async def cb_ach_equip_title(
    call: CallbackQuery,
    user: Any,
    lang: str,
    repo: Repository,
    p2repo: Phase2Repository,
    i18n: I18n,
) -> None:
    code = call.data.split(":")[2]
    ach = ACHIEVEMENT_BY_CODE.get(code)
    if ach is None:
        return
    await p2repo.set_active_title(user["id"], code)
    title = i18n.t(ach["title_key"], lang)
    await call.answer(i18n.t("achievements.title_equipped", lang, title=title), show_alert=True)
    text, kb = await _build_ach_view(user["id"], lang, repo, p2repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data == "ach:frames")
async def cb_ach_frames(call: CallbackQuery, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    fresh = await repo.get_user(user["id"])
    raw = fresh["unlocked_frames"]
    frames = json.loads(raw) if isinstance(raw, str) else list(raw or ["default"])
    rows = []
    for f in frames:
        mark = " ✅" if f == fresh["active_frame"] else ""
        rows.append([InlineKeyboardButton(text=f"{i18n.t(f'frames.{f}', lang)}{mark}", callback_data=f"ach:setframe:{f}")])
    rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="ach:menu")])
    await call.answer()
    if call.message.photo:
        await call.message.answer(i18n.t("profile.frame_title", lang), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    else:
        await call.message.edit_text(i18n.t("profile.frame_title", lang), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("ach:setframe:"))
async def cb_ach_set_frame(call: CallbackQuery, user: Any, lang: str, p2repo: Phase2Repository, i18n: I18n) -> None:
    code = call.data.split(":")[2]
    ok = await p2repo.set_active_frame(user["id"], code)
    if not ok:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    await call.answer(i18n.t("profile.frame_set_ok", lang, frame=i18n.t(f"frames.{code}", lang)), show_alert=True)
