from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

from config import RARITY_ORDER, SHOP_PRODUCTS, STAR_UPGRADE_COINS
from utils.formatting import RARITY_EMOJI, format_number, format_stars
from utils.i18n import I18n


def main_menu_kb(i18n: I18n, lang: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=i18n.t("menu.chests", lang)), KeyboardButton(text=i18n.t("menu.collection", lang))],
            [KeyboardButton(text=i18n.t("menu.battles_hub", lang)), KeyboardButton(text=i18n.t("menu.trade_hub", lang))],
            [KeyboardButton(text=i18n.t("menu.activity_hub", lang)), KeyboardButton(text=i18n.t("menu.profile", lang))],
        ],
        resize_keyboard=True,
    )


def battles_hub_kb(i18n: I18n, lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=i18n.t("menu.arena", lang), callback_data="arena:menu"),
                InlineKeyboardButton(text=i18n.t("menu.tower", lang), callback_data="twr:menu"),
            ],
            [InlineKeyboardButton(text=i18n.t("menu.deck", lang), callback_data="deck:view")],
        ]
    )


def trade_hub_kb(i18n: I18n, lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=i18n.t("menu.marketplace", lang), callback_data="mkt:list:all:1"),
                InlineKeyboardButton(text=i18n.t("menu.auction", lang), callback_data="auc:list:1"),
            ],
            [
                InlineKeyboardButton(text=i18n.t("menu.trade", lang), callback_data="trd:menu"),
                InlineKeyboardButton(text=i18n.t("menu.shop", lang), callback_data="shop:menu"),
            ],
        ]
    )


def activity_hub_kb(i18n: I18n, lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=i18n.t("menu.quests", lang), callback_data="quest:menu"),
                InlineKeyboardButton(text=i18n.t("menu.battle_pass", lang), callback_data="bp:menu"),
            ],
            [
                InlineKeyboardButton(text=i18n.t("menu.expeditions", lang), callback_data="exp:menu"),
                InlineKeyboardButton(text=i18n.t("menu.achievements", lang), callback_data="ach:menu"),
            ],
            [InlineKeyboardButton(text=i18n.t("menu.leaderboard", lang), callback_data="lb:elo")],
        ]
    )


def language_kb(i18n: I18n, lang: str, back_to: str = "") -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text=i18n.t("start.lang_uz", lang), callback_data="lang:uz"),
            InlineKeyboardButton(text=i18n.t("start.lang_ru", lang), callback_data="lang:ru"),
        ]
    ]
    if back_to:
        rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data=back_to)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def gacha_menu_kb(i18n: I18n, lang: str, std_price: int, prem_price: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=i18n.t("gacha.btn_free", lang), callback_data="gacha:open:free")],
            [InlineKeyboardButton(text=i18n.t("gacha.btn_standard", lang, price=format_number(std_price)), callback_data="gacha:open:standard")],
            [InlineKeyboardButton(text=i18n.t("gacha.btn_premium", lang, price=format_number(prem_price)), callback_data="gacha:open:premium")],
            [InlineKeyboardButton(text=i18n.t("gacha.btn_buy_stars", lang), callback_data="shop:menu")],
        ]
    )


def gacha_result_kb(i18n: I18n, lang: str, chest_type: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=i18n.t("gacha.btn_open_again", lang), callback_data=f"gacha:open:{chest_type}")],
            [
                InlineKeyboardButton(text=i18n.t("gacha.btn_to_collection", lang), callback_data="col:list:1"),
                InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="gacha:menu"),
            ],
        ]
    )


def collection_kb(
    i18n: I18n,
    lang: str,
    cards: Sequence[Any],
    page: int,
    pages: int,
    sort_by: str,
) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for c in cards:
        emoji = RARITY_EMOJI.get(c["rarity"], "⚪")
        stars_txt = f"{c['stars']}⭐"
        qty_txt = f" x{c['quantity']}" if c["quantity"] > 1 else ""
        deck_txt = f" 🛡{c['deck_slot']}" if c.get("deck_slot") else ""
        label = f"{emoji} {c['name'][:18]} {stars_txt} [{c['power']}]{qty_txt}{deck_txt}"
        rows.append([InlineKeyboardButton(text=label, callback_data=f"col:view:{c['id']}:{page}")])

    nav: List[InlineKeyboardButton] = []
    if page > 1:
        nav.append(InlineKeyboardButton(text=i18n.t("common.prev", lang), callback_data=f"col:list:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page}/{pages}", callback_data="noop"))
    if page < pages:
        nav.append(InlineKeyboardButton(text=i18n.t("common.next", lang), callback_data=f"col:list:{page + 1}"))
    rows.append(nav)

    sort_label = i18n.t(f"collection.sort_{sort_by}", lang)
    rows.append(
        [
            InlineKeyboardButton(text=i18n.t("collection.btn_filter_rarity", lang), callback_data="col:filter_rarity"),
            InlineKeyboardButton(text=i18n.t("collection.btn_filter_stars", lang), callback_data="col:filter_stars"),
            InlineKeyboardButton(text=i18n.t("collection.btn_filter_anime", lang), callback_data="col:filter_anime"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text=i18n.t("collection.btn_sort", lang, sort=sort_label), callback_data="col:cycle_sort"),
            InlineKeyboardButton(text=i18n.t("collection.btn_reset", lang), callback_data="col:reset"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def card_detail_kb(
    i18n: I18n,
    lang: str,
    card: Any,
    back_page: int,
    sell_price: int,
) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    uc_id = card["id"]
    stars = int(card["stars"])
    qty = int(card["quantity"])

    if stars < 5:
        cost = STAR_UPGRADE_COINS[stars]
        rows.append(
            [InlineKeyboardButton(text=i18n.t("collection.btn_upgrade", lang, coins=format_number(cost)), callback_data=f"col:upgrade:{uc_id}")]
        )
    if qty >= 2:
        rows.append(
            [InlineKeyboardButton(text=i18n.t("collection.btn_sell_dup", lang, price=format_number(sell_price)), callback_data=f"col:selldup:{uc_id}")]
        )

    rows.append(
        [
            InlineKeyboardButton(text=i18n.t("collection.btn_put_deck", lang, slot=1), callback_data=f"deck:set:1:{uc_id}"),
            InlineKeyboardButton(text=i18n.t("collection.btn_put_deck", lang, slot=2), callback_data=f"deck:set:2:{uc_id}"),
            InlineKeyboardButton(text=i18n.t("collection.btn_put_deck", lang, slot=3), callback_data=f"deck:set:3:{uc_id}"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text=i18n.t("collection.btn_list_market", lang), callback_data=f"mkt:sell:{uc_id}"),
            InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data=f"col:list:{back_page}"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def deck_kb(i18n: I18n, lang: str, deck_map: Dict[int, Any]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=i18n.t("deck.btn_autofill", lang), callback_data="deck:autofill")]
    ]
    for slot in (1, 2, 3):
        line = [InlineKeyboardButton(text=i18n.t("deck.btn_choose_slot", lang, slot=slot), callback_data=f"deck:pick:{slot}:1")]
        if slot in deck_map:
            line.append(InlineKeyboardButton(text=i18n.t("deck.btn_clear_slot", lang, slot=slot), callback_data=f"deck:clear:{slot}"))
        rows.append(line)
    rows.append([InlineKeyboardButton(text=i18n.t("menu.arena", lang), callback_data="arena:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def arena_menu_kb(i18n: I18n, lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=i18n.t("arena.btn_pve", lang), callback_data="arena:start:pve")],
            [InlineKeyboardButton(text=i18n.t("arena.btn_pvp_live", lang), callback_data="arena:queue:join")],
            [InlineKeyboardButton(text=i18n.t("arena.btn_pvp_ranked", lang), callback_data="arena:start:pvp_ranked")],
            [InlineKeyboardButton(text=i18n.t("menu.deck", lang), callback_data="deck:view")],
        ]
    )


def arena_actions_kb(i18n: I18n, lang: str, battle_id: str, resting: bool) -> InlineKeyboardMarkup:
    heavy_label = i18n.t("arena.btn_heavy_cd", lang) if resting else i18n.t("arena.btn_heavy", lang)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=i18n.t("arena.btn_attack", lang), callback_data=f"bat:{battle_id}:attack"),
                InlineKeyboardButton(text=heavy_label, callback_data=f"bat:{battle_id}:heavy"),
            ],
            [
                InlineKeyboardButton(text=i18n.t("arena.btn_defend", lang), callback_data=f"bat:{battle_id}:defend"),
                InlineKeyboardButton(text=i18n.t("arena.btn_switch", lang), callback_data=f"bat:{battle_id}:switch_menu"),
            ],
        ]
    )


def arena_switch_kb(i18n: I18n, lang: str, battle_id: str, fighters: Sequence[Any], active_idx: int) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for idx, f in enumerate(fighters):
        if idx == active_idx or not f.alive:
            continue
        label = f"{f.name} ({f.hp}/{f.max_hp} HP • {f.element.upper()})"
        rows.append([InlineKeyboardButton(text=label, callback_data=f"bat:{battle_id}:switch:{idx}")])
    rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data=f"bat:{battle_id}:refresh")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def shop_kb(i18n: I18n, lang: str) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for prod in SHOP_PRODUCTS.values():
        title = i18n.t(prod.title_key, lang)
        rows.append(
            [InlineKeyboardButton(text=i18n.t("shop.btn_item", lang, title=title, stars=prod.stars), callback_data=f"shop:buy:{prod.product_id}")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def market_list_kb(i18n: I18n, lang: str, listings: Sequence[Any], page: int, pages: int, mode: str) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for item in listings:
        curr = "💰" if item["currency"] == "coins" else "💎"
        label = f"#{item['id']} {item['stars']}⭐ {item['name'][:16]} — {format_number(item['price'])} {curr}"
        rows.append([InlineKeyboardButton(text=label, callback_data=f"mkt:view:{item['id']}:{page}:{mode}")])

    nav: List[InlineKeyboardButton] = []
    if page > 1:
        nav.append(InlineKeyboardButton(text=i18n.t("common.prev", lang), callback_data=f"mkt:list:{mode}:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page}/{pages}", callback_data="noop"))
    if page < pages:
        nav.append(InlineKeyboardButton(text=i18n.t("common.next", lang), callback_data=f"mkt:list:{mode}:{page + 1}"))
    rows.append(nav)

    rows.append(
        [
            InlineKeyboardButton(text=i18n.t("marketplace.btn_all", lang), callback_data="mkt:list:all:1"),
            InlineKeyboardButton(text=i18n.t("marketplace.btn_coins", lang), callback_data="mkt:list:coins:1"),
            InlineKeyboardButton(text=i18n.t("marketplace.btn_gems", lang), callback_data="mkt:list:gems:1"),
        ]
    )
    rows.append([InlineKeyboardButton(text=i18n.t("marketplace.btn_my_listings", lang), callback_data="mkt:list:mine:1")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def market_detail_kb(
    i18n: I18n,
    lang: str,
    listing: Any,
    viewer_id: int,
    back_page: int,
    back_mode: str,
) -> InlineKeyboardMarkup:
    curr = i18n.t(f"common.{listing['currency']}", lang)
    rows: List[List[InlineKeyboardButton]] = []
    if listing["seller_id"] == viewer_id:
        rows.append(
            [InlineKeyboardButton(text=i18n.t("marketplace.btn_cancel_listing", lang), callback_data=f"mkt:cancel:{listing['id']}")]
        )
    else:
        rows.append(
            [InlineKeyboardButton(text=i18n.t("marketplace.btn_buy", lang, price=format_number(listing["price"]), curr=curr), callback_data=f"mkt:buy:{listing['id']}")]
        )
    rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data=f"mkt:list:{back_mode}:{back_page}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def quests_kb(i18n: I18n, lang: str, quests: Sequence[Any], streak_ready: bool) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    if streak_ready:
        rows.append([InlineKeyboardButton(text=i18n.t("quests.btn_claim_streak", lang), callback_data="quest:streak")])
    for q in quests:
        if not q["claimed"] and q["progress"] >= q["target"]:
            title = i18n.t(f"quests.q_{q['quest_code']}", lang)
            rows.append(
                [InlineKeyboardButton(text=i18n.t("quests.btn_claim_quest", lang, title=title), callback_data=f"quest:claim:{q['quest_code']}")]
            )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def leaderboard_kb(i18n: I18n, lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=i18n.t("leaderboard.btn_elo", lang), callback_data="lb:elo"),
                InlineKeyboardButton(text=i18n.t("leaderboard.btn_power", lang), callback_data="lb:power"),
                InlineKeyboardButton(text=i18n.t("leaderboard.btn_collection", lang), callback_data="lb:collection"),
            ]
        ]
    )


def admin_main_kb(i18n: I18n, lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=i18n.t("admin.btn_switches", lang), callback_data="adm:switches")],
            [InlineKeyboardButton(text=i18n.t("admin.btn_rates", lang), callback_data="adm:rates")],
            [
                InlineKeyboardButton(text=i18n.t("admin.btn_banner", lang), callback_data="adm:banner"),
                InlineKeyboardButton(text=i18n.t("admin.btn_promo", lang), callback_data="adm:promo"),
            ],
            [
                InlineKeyboardButton(text=i18n.t("admin.btn_settle_auctions", lang), callback_data="adm:settle_auc"),
                InlineKeyboardButton(text=i18n.t("admin.btn_tower_payout", lang), callback_data="adm:tower_payout"),
            ],
            [InlineKeyboardButton(text=i18n.t("admin.btn_users", lang), callback_data="adm:users")],
            [InlineKeyboardButton(text=i18n.t("admin.btn_broadcast", lang), callback_data="adm:broadcast")],
            [
                InlineKeyboardButton(text=i18n.t("admin.btn_add_card", lang), callback_data="adm:add_card"),
                InlineKeyboardButton(text=i18n.t("admin.btn_jikan_import", lang), callback_data="adm:jikan"),
            ],
            [InlineKeyboardButton(text=i18n.t("admin.btn_refresh", lang), callback_data="adm:main")],
        ]
    )


def admin_switches_kb(i18n: I18n, lang: str, settings: Dict[str, Any]) -> InlineKeyboardMarkup:
    items = [
        ("maintenance_mode", "admin.sw_maintenance", False),
        ("arena_enabled", "admin.sw_arena", True),
        ("gacha_enabled", "admin.sw_gacha", True),
        ("marketplace_enabled", "admin.sw_marketplace", True),
        ("stars_enabled", "admin.sw_stars", True),
        ("tower_enabled", "admin.sw_tower", True),
        ("expeditions_enabled", "admin.sw_expeditions", True),
        ("battle_pass_enabled", "admin.sw_battle_pass", True),
        ("trade_enabled", "admin.sw_trade", True),
        ("auction_enabled", "admin.sw_auction", True),
        ("achievements_enabled", "admin.sw_achievements", True),
        ("banners_enabled", "admin.sw_banners", True),
        ("promo_enabled", "admin.sw_promo", True),
    ]
    rows: List[List[InlineKeyboardButton]] = []
    for key, label_key, default in items:
        state = bool(settings.get(key, default))
        badge = i18n.t("common.on", lang) if state else i18n.t("common.off", lang)
        rows.append([InlineKeyboardButton(text=f"{i18n.t(label_key, lang)}: {badge}", callback_data=f"adm:toggle:{key}")])
    rows.append([InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="adm:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_rates_kb(i18n: I18n, lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=i18n.t("admin.btn_edit_rates", lang), callback_data="adm:edit_rates")],
            [InlineKeyboardButton(text=i18n.t("admin.btn_edit_comm", lang), callback_data="adm:edit_comm")],
            [InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="adm:main")],
        ]
    )


def admin_user_kb(i18n: I18n, lang: str, target_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=i18n.t("admin.btn_give_coins", lang), callback_data=f"adm:u_coins:{target_id}"),
                InlineKeyboardButton(text=i18n.t("admin.btn_give_gems", lang), callback_data=f"adm:u_gems:{target_id}"),
            ],
            [
                InlineKeyboardButton(text=i18n.t("admin.btn_give_card", lang), callback_data=f"adm:u_card:{target_id}"),
                InlineKeyboardButton(text=i18n.t("admin.btn_give_vip", lang), callback_data=f"adm:u_vip:{target_id}"),
            ],
            [InlineKeyboardButton(text=i18n.t("admin.btn_toggle_ban", lang), callback_data=f"adm:u_ban:{target_id}")],
            [InlineKeyboardButton(text=i18n.t("common.back", lang), callback_data="adm:main")],
        ]
    )
