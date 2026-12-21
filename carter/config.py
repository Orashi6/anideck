from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Set

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _parse_admin_ids(raw: str) -> Set[int]:
    ids: Set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
    return ids


@dataclass(frozen=True)
class ShopProduct:
    product_id: str
    stars: int
    kind: str  # 'gems', 'premium_chest', 'vip'
    amount: int
    title_key: str
    desc_key: str


SHOP_PRODUCTS: Dict[str, ShopProduct] = {
    "gems_50": ShopProduct(
        product_id="gems_50",
        stars=50,
        kind="gems",
        amount=50,
        title_key="shop.item_gems_50_title",
        desc_key="shop.item_gems_50_desc",
    ),
    "gems_150": ShopProduct(
        product_id="gems_150",
        stars=125,
        kind="gems",
        amount=150,
        title_key="shop.item_gems_150_title",
        desc_key="shop.item_gems_150_desc",
    ),
    "gems_400": ShopProduct(
        product_id="gems_400",
        stars=300,
        kind="gems",
        amount=400,
        title_key="shop.item_gems_400_title",
        desc_key="shop.item_gems_400_desc",
    ),
    "premium_chest_1": ShopProduct(
        product_id="premium_chest_1",
        stars=40,
        kind="premium_chest",
        amount=1,
        title_key="shop.item_chest_1_title",
        desc_key="shop.item_chest_1_desc",
    ),
    "premium_chest_5": ShopProduct(
        product_id="premium_chest_5",
        stars=175,
        kind="premium_chest",
        amount=5,
        title_key="shop.item_chest_5_title",
        desc_key="shop.item_chest_5_desc",
    ),
    "vip_30d": ShopProduct(
        product_id="vip_30d",
        stars=250,
        kind="vip",
        amount=30,
        title_key="shop.item_vip_30d_title",
        desc_key="shop.item_vip_30d_desc",
    ),
    "battle_pass_premium": ShopProduct(
        product_id="battle_pass_premium",
        stars=200,
        kind="battle_pass",
        amount=1,
        title_key="shop.item_bp_title",
        desc_key="shop.item_bp_desc",
    ),
}

# Battle Pass XP rewards & tuning
BP_XP_PER_LEVEL: int = 120
BP_MAX_LEVEL: int = 30
BP_XP_SOURCES: Dict[str, int] = {
    "chest": 20,
    "arena_win": 35,
    "arena_loss": 15,
    "tower_clear": 45,
    "upgrade": 40,
    "quest_claim": 30,
    "expedition_claim": 25,
}

# Profile frames metadata (name keys + RGB border colors)
PROFILE_FRAMES: Dict[str, Dict[str, object]] = {
    "default": {"color": (148, 163, 184), "glow": (71, 85, 105)},
    "season_s1": {"color": (250, 204, 21), "glow": (234, 88, 12)},
    "tower_master": {"color": (192, 132, 252), "glow": (126, 34, 206)},
    "collector_gold": {"color": (56, 189, 248), "glow": (14, 165, 233)},
}

# Expedition duration options (hours -> reward multiplier)
EXPEDITION_DURATIONS: Dict[int, float] = {
    2: 1.0,
    6: 2.6,
    12: 5.0,
}

# Tower weekly TOP-10 Gems rewards
TOWER_WEEKLY_REWARDS: List[int] = [100, 75, 55, 40, 30, 25, 20, 15, 12, 10]

RARITY_ORDER: List[str] = ["common", "rare", "epic", "legendary", "mythic"]
ELEMENTS: List[str] = ["fire", "water", "wind", "earth", "light", "dark"]
CLASSES: List[str] = ["warrior", "mage", "assassin", "tank", "archer", "support"]

# Default rarity drop rates (%)
DEFAULT_DROP_RATES: Dict[str, float] = {
    "common": 55.0,
    "rare": 25.0,
    "epic": 13.0,
    "legendary": 5.5,
    "mythic": 1.5,
}

# Coin cost to upgrade a card from star S -> S+1 (requires 3 duplicates + coins)
STAR_UPGRADE_COINS: Dict[int, int] = {
    1: 300,
    2: 750,
    3: 1800,
    4: 4000,
}
STAR_UPGRADE_DUPLICATES: int = 3
STAR_STAT_MULTIPLIER: float = 1.20  # +20% per star level

# Duplicate sell values in coins (multiplied by star level)
RARITY_SELL_COINS: Dict[str, int] = {
    "common": 40,
    "rare": 100,
    "epic": 260,
    "legendary": 750,
    "mythic": 2000,
}

# Base power weights
def calc_power(hp: int, atk: int, defense: int, spd: int) -> int:
    return int(round(hp * 0.45 + atk * 2.2 + defense * 1.6 + spd * 1.3))


def calc_star_stats(base_hp: int, base_atk: int, base_def: int, base_spd: int, stars: int) -> Dict[str, int]:
    mult = STAR_STAT_MULTIPLIER ** max(0, stars - 1)
    hp = max(1, int(round(base_hp * mult)))
    atk = max(1, int(round(base_atk * mult)))
    defense = max(1, int(round(base_def * mult)))
    spd = max(1, int(round(base_spd * mult)))
    return {
        "hp": hp,
        "atk": atk,
        "def": defense,
        "spd": spd,
        "power": calc_power(hp, atk, defense, spd),
    }


@dataclass(frozen=True)
class Config:
    bot_token: str
    database_url: str
    admin_ids: Set[int] = field(default_factory=set)
    jikan_base_url: str = "https://api.jikan.moe/v4"
    jikan_delay_sec: float = 0.75
    cards_cache_dir: Path = BASE_DIR / "assets" / "cards_cache"
    fonts_dir: Path = BASE_DIR / "assets" / "fonts"
    locales_dir: Path = BASE_DIR / "locales"
    schema_path: Path = BASE_DIR / "schema.sql"
    migrations_dir: Path = BASE_DIR / "database" / "migrations"
    log_level: str = "INFO"
    referral_bonus_coins: int = 300
    referral_bonus_spins: int = 1
    max_deck_size: int = 3
    cards_per_page: int = 6
    market_per_page: int = 5
    leaderboard_size: int = 10
    pve_win_coins: int = 110
    pve_loss_coins: int = 25
    pvp_win_coins: int = 200
    pvp_loss_coins: int = 40
    pvp_win_gems: int = 3
    vip_coin_bonus: float = 0.25  # +25% arena coins for VIP


def load_config() -> Config:
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not bot_token:
        raise ValueError("BOT_TOKEN is missing in environment / .env")
    if not database_url:
        raise ValueError("DATABASE_URL is missing in environment / .env")

    cards_cache_dir = Path(os.getenv("CARDS_CACHE_DIR", str(BASE_DIR / "assets" / "cards_cache")))
    cards_cache_dir.mkdir(parents=True, exist_ok=True)
    fonts_dir = BASE_DIR / "assets" / "fonts"
    fonts_dir.mkdir(parents=True, exist_ok=True)

    return Config(
        bot_token=bot_token,
        database_url=database_url,
        admin_ids=_parse_admin_ids(os.getenv("ADMIN_IDS", "")),
        jikan_base_url=os.getenv("JIKAN_BASE_URL", "https://api.jikan.moe/v4").rstrip("/"),
        jikan_delay_sec=float(os.getenv("JIKAN_DELAY_SEC", "0.75")),
        cards_cache_dir=cards_cache_dir,
        fonts_dir=fonts_dir,
        locales_dir=BASE_DIR / "locales",
        schema_path=BASE_DIR / "schema.sql",
        migrations_dir=BASE_DIR / "database" / "migrations",
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
    )
