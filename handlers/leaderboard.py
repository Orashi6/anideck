from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from bot.keyboards import leaderboard_kb
from config import Config
from database.repositories import Repository
from utils.formatting import escape_html, format_number
from utils.i18n import I18n

router = Router(name="leaderboard")

MEDALS = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


async def _build_lb(category: str, lang: str, repo: Repository, i18n: I18n, config: Config) -> str:
    if category == "power":
        rows = await repo.get_leaderboard_deck_power(config.leaderboard_size)
        cat_lbl = i18n.t("leaderboard.cat_power", lang)
        unit = i18n.t("leaderboard.unit_power", lang)
    elif category == "collection":
        rows = await repo.get_leaderboard_collection(config.leaderboard_size)
        cat_lbl = i18n.t("leaderboard.cat_collection", lang)
        unit = i18n.t("leaderboard.unit_collection", lang)
    else:
        rows = await repo.get_leaderboard_elo(config.leaderboard_size)
        cat_lbl = i18n.t("leaderboard.cat_elo", lang)
        unit = i18n.t("leaderboard.unit_elo", lang)

    if not rows:
        body = i18n.t("leaderboard.empty", lang)
    else:
        lines = []
        for idx, r in enumerate(rows):
            medal = MEDALS[idx] if idx < len(MEDALS) else f"{idx + 1}."
            lines.append(
                i18n.t(
                    "leaderboard.row",
                    lang,
                    medal=medal,
                    name=escape_html(r["first_name"] or r["username"] or f"ID {r['id']}"),
                    score=format_number(r["score"]),
                    unit=unit,
                )
            )
        body = "\n".join(lines)
    return i18n.t("leaderboard.title", lang, category=cat_lbl, rows=body)


@router.message(Command("leaderboard"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.leaderboard"))
async def cmd_leaderboard(message: Message, lang: str, repo: Repository, i18n: I18n, config: Config) -> None:
    text = await _build_lb("elo", lang, repo, i18n, config)
    await message.answer(text, reply_markup=leaderboard_kb(i18n, lang))


@router.callback_query(F.data.startswith("lb:"))
async def cb_leaderboard(call: CallbackQuery, lang: str, repo: Repository, i18n: I18n, config: Config) -> None:
    cat = call.data.split(":")[1]
    await call.answer()
    text = await _build_lb(cat, lang, repo, i18n, config)
    try:
        await call.message.edit_text(text, reply_markup=leaderboard_kb(i18n, lang))
    except Exception:
        pass
