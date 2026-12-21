from __future__ import annotations

import random
from typing import Any, Dict, List, Optional, Tuple

from config import BP_MAX_LEVEL, EXPEDITION_DURATIONS

# ------------------------------------------------------------------
# ACHIEVEMENTS & TITLES
# ------------------------------------------------------------------

ACHIEVEMENT_DEFS: List[Dict[str, Any]] = [
    {
        "code": "chests_100",
        "metric": "chests_opened",
        "target": 100,
        "reward_gems": 40,
        "name_key": "achievements.a_chests_100",
        "title_key": "achievements.t_chests_100",
        "frame": "collector_gold",
    },
    {
        "code": "first_5star",
        "metric": "has_5star",
        "target": 1,
        "reward_gems": 50,
        "name_key": "achievements.a_first_5star",
        "title_key": "achievements.t_first_5star",
        "frame": None,
    },
    {
        "code": "tower_20",
        "metric": "tower_floor",
        "target": 20,
        "reward_gems": 60,
        "name_key": "achievements.a_tower_20",
        "title_key": "achievements.t_tower_20",
        "frame": "tower_master",
    },
    {
        "code": "market_5",
        "metric": "market_sales",
        "target": 5,
        "reward_gems": 25,
        "name_key": "achievements.a_market_5",
        "title_key": "achievements.t_market_5",
        "frame": None,
    },
    {
        "code": "pvp_10",
        "metric": "wins_pvp",
        "target": 10,
        "reward_gems": 35,
        "name_key": "achievements.a_pvp_10",
        "title_key": "achievements.t_pvp_10",
        "frame": None,
    },
    {
        "code": "exp_5",
        "metric": "expeditions_done",
        "target": 5,
        "reward_gems": 20,
        "name_key": "achievements.a_exp_5",
        "title_key": "achievements.t_exp_5",
        "frame": None,
    },
]

ACHIEVEMENT_BY_CODE: Dict[str, Dict[str, Any]] = {a["code"]: a for a in ACHIEVEMENT_DEFS}


# ------------------------------------------------------------------
# BATTLE PASS 30-LEVEL REWARD TABLE
# ------------------------------------------------------------------

def get_bp_level_rewards(level: int) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Returns (free_reward_dict, premium_reward_dict) for BP level 1..30."""
    level = max(1, min(BP_MAX_LEVEL, int(level)))
    free: Dict[str, Any] = {"coins": 100 + level * 25, "gems": 0, "spins": 0}
    prem: Dict[str, Any] = {"coins": 150 + level * 35, "gems": 5 + (level // 3), "spins": 0}

    if level % 5 == 0:
        free["spins"] = 1
        prem["spins"] = 1
    if level in (10, 20):
        prem["card_rarity"] = "legendary"
    if level == 15:
        free["gems"] = 10
        prem["frame"] = "season_s1"
    if level == 30:
        free["gems"] = 25
        free["card_rarity"] = "epic"
        prem["gems"] = 50
        prem["card_rarity"] = "mythic"
    return free, prem


def format_bp_reward_short(reward: Dict[str, Any]) -> str:
    parts: List[str] = []
    if reward.get("coins"):
        parts.append(f"{reward['coins']}💰")
    if reward.get("gems"):
        parts.append(f"{reward['gems']}💎")
    if reward.get("spins"):
        parts.append(f"{reward['spins']}🎫")
    if reward.get("card_rarity"):
        parts.append(f"🃏{reward['card_rarity'][:3].upper()}")
    if reward.get("frame"):
        parts.append("🖼")
    return " ".join(parts) or "-"


# ------------------------------------------------------------------
# TOWER REWARDS & ENEMY SCALING
# ------------------------------------------------------------------

def calc_tower_floor_rewards(floor: int) -> Dict[str, Any]:
    is_boss = floor % 10 == 0
    coins = 90 + floor * 22 + (300 if is_boss else 0)
    gems = (15 if is_boss else (3 if floor % 5 == 0 else 1)) + (floor // 15)
    spins = 1 if (is_boss or floor % 5 == 0) else 0
    return {"coins": coins, "gems": gems, "spins": spins, "is_boss": is_boss}


def build_tower_enemy_deck(floor: int, catalog_cards: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Builds a 3-card scaling PvE dungeon squad; every 10th floor features a boosted Boss lead."""
    is_boss = floor % 10 == 0
    scale = 0.78 + (floor - 1) * 0.065
    preferred_rarities = (
        ["mythic", "legendary"]
        if floor >= 25 or is_boss
        else (["epic", "legendary"] if floor >= 12 else ["common", "rare", "epic"])
    )
    preferred = [c for c in catalog_cards if c.get("rarity") in preferred_rarities] or catalog_cards
    chosen = random.sample(preferred, k=min(3, len(preferred))) if preferred else []
    while len(chosen) < 3 and catalog_cards:
        chosen.append(dict(random.choice(catalog_cards)))

    deck: List[Dict[str, Any]] = []
    for idx, c in enumerate(chosen[:3]):
        boss_mult = 1.30 if (is_boss and idx == 0) else 1.0
        stars = min(5, max(1, 1 + floor // 8))
        star_mult = 1.2 ** (stars - 1)
        hp = int(round(int(c.get("base_hp", 600)) * scale * boss_mult * (0.9 + 0.1 * star_mult)))
        atk = int(round(int(c.get("base_atk", 120)) * scale * boss_mult * 0.9))
        defense = int(round(int(c.get("base_def", 90)) * scale * boss_mult * 0.9))
        spd = int(round(int(c.get("base_spd", 90)) * (0.9 + min(0.5, floor * 0.015))))
        name = f"BOSS {c.get('name', 'Enemy')}" if (is_boss and idx == 0) else str(c.get("name", "Enemy"))
        deck.append(
            {
                "name": name,
                "anime_title": str(c.get("anime_title", "Tower")),
                "rarity": str(c.get("rarity", "rare")),
                "element": str(c.get("element", "dark")),
                "char_class": str(c.get("char_class", "warrior")),
                "stars": stars,
                "hp": max(260, hp),
                "atk": max(55, atk),
                "def": max(40, defense),
                "spd": max(45, spd),
                "image_url": c.get("image_url"),
                "image_local": c.get("image_local"),
            }
        )
    return deck


# ------------------------------------------------------------------
# EXPEDITION REWARDS
# ------------------------------------------------------------------

RARITY_EXP_MULT: Dict[str, float] = {
    "common": 1.0,
    "rare": 1.5,
    "epic": 2.3,
    "legendary": 3.5,
    "mythic": 5.2,
}


def calc_expedition_rewards(rarity: str, stars: int, duration_hours: int) -> Dict[str, int]:
    dur_mult = EXPEDITION_DURATIONS.get(duration_hours, 1.0)
    rar_mult = RARITY_EXP_MULT.get(rarity, 1.0)
    star_mult = 1.0 + 0.30 * max(0, stars - 1)
    coins = int(round(75 * dur_mult * rar_mult * star_mult))
    gems = int(round(1.0 * dur_mult * rar_mult * (0.7 + 0.2 * stars))) if (duration_hours >= 6 or rarity in ("epic", "legendary", "mythic")) else 0
    shards = max(1, int(round(2.5 * dur_mult * rar_mult * star_mult)))
    return {"coins": coins, "gems": max(0, gems), "shards": shards}
