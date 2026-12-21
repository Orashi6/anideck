from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
)

from bot.keyboards import arena_actions_kb, arena_menu_kb, arena_switch_kb
from config import BP_XP_SOURCES, Config
from database.repositories import Repository, calc_elo_delta
from database.repositories_phase2 import Phase2Repository
from services.battle import BattleFighter, BattleManager, BattlePlayer, BattleSession, build_bot_deck
from services.card_renderer import CardRenderer
from services.phase2 import calc_tower_floor_rewards
from services.quests import DAILY_QUEST_DEFS
from utils.formatting import RARITY_EMOJI, escape_html, format_number
from utils.i18n import I18n

logger = logging.getLogger(__name__)
router = Router(name="arena")


def _menu_texts(i18n: I18n, key: str) -> set[str]:
    return {i18n.t(key, "uz"), i18n.t(key, "ru")}


def _format_event(ev: Dict[str, Any], i18n: I18n, lang: str) -> str:
    etype = ev.get("type")
    if etype == "rest":
        return i18n.t("arena.log_rest", lang, actor=escape_html(ev["actor"]))
    if etype == "defend":
        return i18n.t("arena.log_defend", lang, actor=escape_html(ev["actor"]))
    if etype == "dodge":
        return i18n.t("arena.log_dodge", lang, actor=escape_html(ev["actor"]), target=escape_html(ev["target"]))
    if etype == "switch":
        return i18n.t("arena.log_switch", lang, player=escape_html(ev["player"]), card=escape_html(ev["card"]))
    if etype == "ko":
        return i18n.t("arena.log_ko", lang, card=escape_html(ev["card"]))
    if etype == "regen":
        return i18n.t("arena.passive_regen", lang, card=escape_html(ev["actor"]), heal=ev["heal"])
    if etype in ("attack", "heavy"):
        flags = []
        if ev.get("crit"):
            flags.append(i18n.t("arena.flag_crit", lang))
        if ev.get("el_flag") == "adv":
            flags.append(i18n.t("arena.flag_adv", lang))
        elif ev.get("el_flag") == "weak":
            flags.append(i18n.t("arena.flag_weak", lang))
        if ev.get("blocked"):
            flags.append(i18n.t("arena.flag_block", lang))
        if ev.get("shredded"):
            flags.append(" [DEF-15%]")
        key = "arena.log_heavy" if etype == "heavy" else "arena.log_attack"
        return i18n.t(
            key,
            lang,
            actor=escape_html(ev["actor"]),
            target=escape_html(ev["target"]),
            dmg=ev["dmg"],
            flags="".join(flags),
        )
    return ""


async def _render_turn_caption_and_image(
    session: BattleSession,
    viewer_side: int,
    i18n: I18n,
    renderer: CardRenderer,
) -> tuple[bytes, str, Optional[InlineKeyboardMarkup]]:
    viewer = session.players[viewer_side]
    lang = viewer.lang
    p0, p1 = session.players[0], session.players[1]
    mode_lbl = i18n.t(f"arena.mode_{session.mode}", lang)

    log_lines = [_format_event(ev, i18n, lang) for ev in session.events[-4:]]
    log_text = "\n".join(line for line in log_lines if line) or "—"
    banner = log_lines[-1] if log_lines else f"{p0.active.name} vs {p1.active.name}"

    is_my_turn = (not session.finished) and (session.active_side == viewer_side)
    prompt = i18n.t("arena.prompt_your_turn" if is_my_turn else "arena.prompt_opp_turn", lang)

    caption = i18n.t(
        "arena.turn_caption",
        lang,
        mode=mode_lbl,
        turn=session.turn,
        p1_name=escape_html(p0.name),
        p1_card=escape_html(p0.active.name),
        p1_hp=max(0, p0.active.hp),
        p1_max_hp=p0.active.max_hp,
        p2_name=escape_html(p1.name),
        p2_card=escape_html(p1.active.name),
        p2_hp=max(0, p1.active.hp),
        p2_max_hp=p1.active.max_hp,
        log=log_text,
        prompt=prompt,
    )

    png = await renderer.render_battle_screen(
        mode_label=mode_lbl,
        turn=session.turn,
        p1_name=p0.name,
        p2_name=p1.name,
        f1=p0.active.to_render_dict(),
        f2=p1.active.to_render_dict(),
        p1_alive=p0.alive_flags(),
        p2_alive=p1.alive_flags(),
        active_side=session.active_side,
        banner_text=banner,
    )
    kb = arena_actions_kb(i18n, lang, session.battle_id, viewer.active.resting) if is_my_turn else None
    return png, caption, kb


async def _push_battle_view(
    bot: Bot,
    session: BattleSession,
    viewer_side: int,
    i18n: I18n,
    renderer: CardRenderer,
    *,
    force_new: bool = False,
) -> None:
    viewer = session.players[viewer_side]
    if viewer.is_bot or viewer.chat_id is None:
        return
    png, caption, kb = await _render_turn_caption_and_image(session, viewer_side, i18n, renderer)
    file = BufferedInputFile(png, filename="arena.png")
    if not force_new and viewer.message_id is not None:
        try:
            await bot.edit_message_media(
                chat_id=viewer.chat_id,
                message_id=viewer.message_id,
                media=InputMediaPhoto(media=file, caption=caption, parse_mode="HTML"),
                reply_markup=kb,
            )
            return
        except Exception:
            pass
    msg = await bot.send_photo(chat_id=viewer.chat_id, photo=file, caption=caption, reply_markup=kb)
    viewer.message_id = msg.message_id


async def _finish_battle(
    bot: Bot,
    session: BattleSession,
    repo: Repository,
    p2repo: Phase2Repository,
    renderer: CardRenderer,
    i18n: I18n,
    config: Config,
    battle_manager: BattleManager,
) -> None:
    p0, p1 = session.players[0], session.players[1]
    winner_side = session.winner_side
    p0_won = winner_side == 0
    winner_id = session.players[winner_side].user_id if winner_side is not None else None

    p0_user = await repo.get_user(p0.user_id) if p0.user_id else None
    p0_vip = await repo.is_user_vip(p0_user) if p0_user else False

    p0_elo_delta = 0
    p1_elo_delta = 0
    p0_coins = 0
    p0_gems = 0
    p1_coins = 0
    p1_gems = 0
    tower_bonus_card: Optional[Dict[str, Any]] = None
    tower_first_time = False

    if session.mode == "tower" and p0.user_id and session.tower_floor:
        rew = calc_tower_floor_rewards(session.tower_floor)
        if p0_won:
            p0_coins, p0_gems = rew["coins"], rew["gems"]
            tower_first_time, tower_bonus_card = await p2repo.record_tower_clear(
                p0.user_id, session.tower_floor, rew["coins"], rew["gems"], rew["spins"]
            )
            if not tower_first_time:
                p0_coins, p0_gems = 0, 0
    elif session.mode == "pve":
        base_coins = config.pve_win_coins if p0_won else config.pve_loss_coins
        p0_coins = int(round(base_coins * (1 + config.vip_coin_bonus))) if p0_vip else base_coins
        p0_gems = 1 if p0_won else 0
    else:
        p0_elo_delta = calc_elo_delta(p0.elo, p1.elo, p0_won)
        base_p0 = config.pvp_win_coins if p0_won else config.pvp_loss_coins
        p0_coins = int(round(base_p0 * (1 + config.vip_coin_bonus))) if p0_vip else base_p0
        p0_gems = config.pvp_win_gems if p0_won else 0

        if session.mode == "pvp_live" and p1.user_id is not None:
            p1_user = await repo.get_user(p1.user_id)
            p1_vip = await repo.is_user_vip(p1_user) if p1_user else False
            p1_won = winner_side == 1
            p1_elo_delta = calc_elo_delta(p1.elo, p0.elo, p1_won)
            base_p1 = config.pvp_win_coins if p1_won else config.pvp_loss_coins
            p1_coins = int(round(base_p1 * (1 + config.vip_coin_bonus))) if p1_vip else base_p1
            p1_gems = config.pvp_win_gems if p1_won else 0

    if session.mode != "tower":
        await repo.save_battle_result(
            mode=session.mode,
            player1_id=p0.user_id,  # type: ignore[arg-type]
            player2_id=p1.user_id,
            winner_id=winner_id,
            p1_elo_delta=p0_elo_delta,
            p2_elo_delta=p1_elo_delta,
            coins_reward=p0_coins,
            gems_reward=p0_gems,
            turns_count=session.turn,
            battle_log=session.full_log,
            p1_won=p0_won,
            p2_coins_reward=p1_coins,
            p2_gems_reward=p1_gems,
        )
    else:
        await repo.save_battle_result(
            mode="tower",
            player1_id=p0.user_id,  # type: ignore[arg-type]
            player2_id=None,
            winner_id=winner_id,
            p1_elo_delta=0,
            p2_elo_delta=0,
            coins_reward=0,
            gems_reward=0,
            turns_count=session.turn,
            battle_log=session.full_log,
            p1_won=p0_won,
        )

    # Update daily quests & Battle Pass XP
    if session.mode == "pve" and p0_won and p0.user_id:
        await repo.ensure_daily_quests(p0.user_id, DAILY_QUEST_DEFS)
        await repo.increment_quest(p0.user_id, "win_pve", 1)
    elif session.mode in ("pvp_live", "pvp_ranked"):
        for p in (p0, p1):
            if p.user_id and not p.is_bot:
                await repo.ensure_daily_quests(p.user_id, DAILY_QUEST_DEFS)
                await repo.increment_quest(p.user_id, "play_pvp", 1)

    mvp = session.get_mvp_fighter()

    for side, (me, opp, coins, gems, delta, is_vip) in enumerate(
        (
            (p0, p1, p0_coins, p0_gems, p0_elo_delta, p0_vip),
            (p1, p0, p1_coins, p1_gems, p1_elo_delta, False),
        )
    ):
        if me.is_bot or me.chat_id is None or me.user_id is None:
            continue
        if session.mode != "pvp_live" and side == 1:
            continue
        lang = me.lang
        won = winner_side == side
        xp_gain = BP_XP_SOURCES["tower_clear"] if (session.mode == "tower" and won) else (BP_XP_SOURCES["arena_win"] if won else BP_XP_SOURCES["arena_loss"])
        bp_level, _ = await p2repo.add_bp_xp(me.user_id, xp_gain)

        fresh = await repo.get_user(me.user_id)
        title = i18n.t("arena.win_title" if won else "arena.lose_title", lang)
        vip_note = i18n.t("arena.vip_note", lang) if is_vip else ""
        elo_line = ""
        if session.mode in ("pvp_live", "pvp_ranked"):
            sign = f"+{delta}" if delta >= 0 else str(delta)
            elo_line = i18n.t("arena.elo_line", lang, delta=sign, elo=fresh["elo"] if fresh else me.elo + delta)

        mode_lbl = i18n.t(f"arena.mode_{session.mode}", lang)
        caption = i18n.t(
            "arena.result_caption",
            lang,
            title=title,
            mode=mode_lbl,
            opponent=escape_html(opp.name),
            turns=session.turn,
            coins=coins,
            vip_note=vip_note,
            gems=gems,
            elo_line=elo_line,
        )
        caption += "\n" + i18n.t("arena.damage_line", lang, p1_dmg=me.total_damage, p2_dmg=opp.total_damage)
        caption += "\n" + i18n.t("arena.mvp_line", lang, name=escape_html(mvp.name), dmg=mvp.damage_dealt)
        caption += "\n" + i18n.t("arena.bp_xp_line", lang, xp=xp_gain, level=bp_level)

        if me.synergies:
            for syn in me.synergies:
                if syn["type"] == "anime":
                    caption += "\n" + i18n.t("arena.synergy_anime", lang, anime=escape_html(syn["value"]))
                else:
                    caption += "\n" + i18n.t("arena.synergy_element", lang, element=syn["value"].upper())

        if session.mode == "tower" and won and session.tower_floor:
            if tower_bonus_card:
                t_rar = tower_bonus_card["rarity"]
                r_lbl = f"{RARITY_EMOJI.get(t_rar, '⚪')} {i18n.t(f'rarity.{t_rar}', lang)}"
                caption += "\n" + i18n.t("tower.boss_card_won", lang, name=escape_html(tower_bonus_card["name"]), rarity=r_lbl)
            elif not tower_first_time:
                caption += "\n" + i18n.t("tower.repeat_reward", lang)

        res_png = await renderer.render_battle_result(
            won=won,
            mode_label=mode_lbl,
            p1_name=me.name,
            p2_name=opp.name,
            p1_dmg=me.total_damage,
            p2_dmg=opp.total_damage,
            mvp_card=mvp.to_render_dict(),
            mvp_dmg=mvp.damage_dealt,
            turns=session.turn,
            coins=coins,
            gems=gems,
            elo_delta=delta if session.mode in ("pvp_live", "pvp_ranked") else None,
        )

        rematch_cb = "twr:menu" if session.mode == "tower" else "arena:menu"
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=i18n.t("arena.btn_rematch", lang), callback_data=rematch_cb)]]
        )
        try:
            await bot.send_photo(
                me.chat_id,
                photo=BufferedInputFile(res_png, filename="result.png"),
                caption=caption,
                reply_markup=kb,
            )
        except Exception as exc:
            logger.warning("Failed sending battle result to %s: %s", me.chat_id, exc)

    battle_manager.remove(session.battle_id)


async def _build_arena_menu(user_id: int, lang: str, repo: Repository, i18n: I18n) -> tuple[str, InlineKeyboardMarkup]:
    fresh = await repo.get_user(user_id)
    counts = await repo.get_user_summary_counts(user_id)
    text = i18n.t(
        "arena.menu_title",
        lang,
        elo=fresh["elo"],
        power=format_number(counts["deck_power"]),
        wins_pvp=fresh["wins_pvp"],
        losses_pvp=fresh["losses_pvp"],
        wins_pve=fresh["wins_pve"],
        losses_pve=fresh["losses_pve"],
    )
    return text, arena_menu_kb(i18n, lang)


@router.message(Command("arena"))
@router.message(lambda m, i18n: bool(m.text) and m.text in _menu_texts(i18n, "menu.arena"))
async def cmd_arena(
    message: Message,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("arena_enabled", True)):
        await message.answer(i18n.t("common.feature_disabled", lang))
        return
    text, kb = await _build_arena_menu(user["id"], lang, repo, i18n)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "arena:menu")
async def cb_arena_menu(
    call: CallbackQuery,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    i18n: I18n,
) -> None:
    if not bool(settings.get("arena_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return
    await call.answer()
    text, kb = await _build_arena_menu(user["id"], lang, repo, i18n)
    await call.message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("arena:start:"))
async def cb_arena_start(
    call: CallbackQuery,
    bot: Bot,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    p2repo: Phase2Repository,
    battle_manager: BattleManager,
    renderer: CardRenderer,
    i18n: I18n,
    config: Config,
) -> None:
    if not bool(settings.get("arena_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return

    mode = call.data.split(":")[2]
    deck = await repo.get_user_deck(user["id"])
    if len(deck) < 3:
        await call.answer(i18n.t("deck.need_3_cards", lang, count=len(deck)), show_alert=True)
        return

    await repo.leave_pvp_queue(user["id"])
    p0_fighters = [BattleFighter.from_card_dict(c) for c in deck]
    p0 = BattlePlayer(
        user_id=user["id"],
        name=user["first_name"] or "Player",
        elo=int(user["elo"]),
        fighters=p0_fighters,
        lang=lang,
        chat_id=call.message.chat.id,
    )

    if mode == "pve":
        rows = await repo.pool.fetch("SELECT * FROM cards WHERE is_active = TRUE ORDER BY RANDOM() LIMIT 6")
        catalog = [dict(r) for r in rows]
        bot_fighters = build_bot_deck(deck, catalog)
        p1 = BattlePlayer(user_id=None, name="Anime Bot", elo=int(user["elo"]), fighters=bot_fighters, is_bot=True)
    else:
        found = await repo.find_pvp_opponent_deck(user["id"], int(user["elo"]))
        if found is None:
            await call.answer(i18n.t("arena.pvp_no_opponents", lang), show_alert=True)
            return
        opp_user, opp_deck = found
        p1 = BattlePlayer(
            user_id=opp_user["id"],
            name=opp_user["first_name"] or opp_user["username"] or "Opponent",
            elo=int(opp_user["elo"]),
            fighters=[BattleFighter.from_card_dict(c) for c in opp_deck],
            is_bot=True,  # AI controls ranked ghost deck asynchronously
        )
        mode = "pvp_ranked"

    await call.answer()
    session = battle_manager.create_session(mode, p0, p1)

    # If opponent (bot/ghost) has higher SPD and moves first, execute its opening turn
    if session.active_side == 1 and session.players[1].is_bot:
        action, sw = session.choose_bot_action(1)
        session.apply_action(1, action, sw)

    await _push_battle_view(bot, session, 0, i18n, renderer, force_new=True)
    if session.finished:
        await _finish_battle(bot, session, repo, p2repo, renderer, i18n, config, battle_manager)


@router.callback_query(F.data == "arena:queue:join")
async def cb_pvp_queue_join(
    call: CallbackQuery,
    bot: Bot,
    user: Any,
    lang: str,
    settings: Dict[str, Any],
    repo: Repository,
    battle_manager: BattleManager,
    renderer: CardRenderer,
    i18n: I18n,
) -> None:
    if not bool(settings.get("arena_enabled", True)):
        await call.answer(i18n.t("common.feature_disabled", lang), show_alert=True)
        return

    deck = await repo.get_user_deck(user["id"])
    if len(deck) < 3:
        await call.answer(i18n.t("deck.need_3_cards", lang, count=len(deck)), show_alert=True)
        return

    deck_power = sum(int(c["power"]) for c in deck)
    opponent = await repo.join_pvp_queue(user["id"], int(user["elo"]), deck_power)
    if opponent is None:
        await call.answer()
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=i18n.t("arena.btn_pvp_ranked", lang), callback_data="arena:start:pvp_ranked")],
                [InlineKeyboardButton(text=i18n.t("arena.btn_cancel_queue", lang), callback_data="arena:queue:leave")],
            ]
        )
        await call.message.answer(i18n.t("arena.queue_waiting", lang, elo=user["elo"]), reply_markup=kb)
        return

    opp_deck = await repo.get_user_deck(opponent["user_id"])
    if len(opp_deck) < 3:
        await call.answer(i18n.t("arena.pvp_no_opponents", lang), show_alert=True)
        return

    await call.answer()
    p0 = BattlePlayer(
        user_id=user["id"],
        name=user["first_name"] or "Player",
        elo=int(user["elo"]),
        fighters=[BattleFighter.from_card_dict(c) for c in deck],
        lang=lang,
        chat_id=call.message.chat.id,
    )
    p1 = BattlePlayer(
        user_id=opponent["user_id"],
        name=opponent["first_name"] or opponent["username"] or "Player",
        elo=int(opponent["elo"]),
        fighters=[BattleFighter.from_card_dict(c) for c in opp_deck],
        lang=opponent["language"] or "uz",
        is_bot=False,
        chat_id=opponent["user_id"],
    )
    session = battle_manager.create_session("pvp_live", p0, p1)

    await bot.send_message(
        p0.chat_id,
        i18n.t("arena.live_matched", p0.lang, opponent=escape_html(p1.name), opp_elo=p1.elo),
    )
    await bot.send_message(
        p1.chat_id,
        i18n.t("arena.live_matched", p1.lang, opponent=escape_html(p0.name), opp_elo=p0.elo),
    )
    await _push_battle_view(bot, session, 0, i18n, renderer, force_new=True)
    await _push_battle_view(bot, session, 1, i18n, renderer, force_new=True)


@router.callback_query(F.data == "arena:queue:leave")
async def cb_pvp_queue_leave(call: CallbackQuery, user: Any, lang: str, repo: Repository, i18n: I18n) -> None:
    await repo.leave_pvp_queue(user["id"])
    await call.answer(i18n.t("arena.queue_cancelled", lang), show_alert=True)
    text, kb = await _build_arena_menu(user["id"], lang, repo, i18n)
    await call.message.edit_text(text, reply_markup=kb)


@router.callback_query(F.data.startswith("bat:"))
async def cb_battle_action(
    call: CallbackQuery,
    bot: Bot,
    user: Any,
    lang: str,
    repo: Repository,
    p2repo: Phase2Repository,
    battle_manager: BattleManager,
    renderer: CardRenderer,
    i18n: I18n,
    config: Config,
) -> None:
    parts = call.data.split(":")
    battle_id = parts[1]
    action = parts[2]
    session = battle_manager.get(battle_id)
    if session is None or session.finished:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return

    side = 0 if session.players[0].user_id == user["id"] else (1 if session.players[1].user_id == user["id"] else -1)
    if side == -1:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return
    if session.active_side != side:
        await call.answer(i18n.t("arena.live_wait_opponent", lang), show_alert=True)
        return

    me = session.players[side]
    if action == "switch_menu":
        if len(me.alive_indices()) <= 1:
            await call.answer(i18n.t("arena.switch_none", lang), show_alert=True)
            return
        await call.answer()
        await call.message.edit_reply_markup(
            reply_markup=arena_switch_kb(i18n, lang, battle_id, me.fighters, me.active_idx)
        )
        return

    if action == "refresh":
        await call.answer()
        await call.message.edit_reply_markup(
            reply_markup=arena_actions_kb(i18n, lang, battle_id, me.active.resting)
        )
        return

    switch_idx = int(parts[3]) if action == "switch" and len(parts) > 3 else None
    events = session.apply_action(side, action, switch_idx=switch_idx)
    if not events:
        await call.answer(i18n.t("common.error_generic", lang), show_alert=True)
        return

    await call.answer()

    # In PvE / Ranked Ghost PvP, execute opponent's AI move right away
    if not session.finished and session.players[session.active_side].is_bot:
        bot_side = session.active_side
        b_action, b_sw = session.choose_bot_action(bot_side)
        bot_events = session.apply_action(bot_side, b_action, switch_idx=b_sw)
        session.events = (events + bot_events)[-4:]

    # Push updated arena PNG to human participants
    for s in (0, 1):
        if not session.players[s].is_bot:
            await _push_battle_view(bot, session, s, i18n, renderer)

    if session.finished:
        await _finish_battle(bot, session, repo, p2repo, renderer, i18n, config, battle_manager)
