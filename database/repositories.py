from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import asyncpg

from config import (
    DEFAULT_DROP_RATES,
    RARITY_ORDER,
    RARITY_SELL_COINS,
    STAR_UPGRADE_COINS,
    STAR_UPGRADE_DUPLICATES,
    calc_power,
    calc_star_stats,
)


def _decode_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def calc_elo_delta(player_elo: int, opponent_elo: int, won: bool, k_factor: int = 32) -> int:
    expected = 1.0 / (1.0 + math.pow(10.0, (opponent_elo - player_elo) / 400.0))
    score = 1.0 if won else 0.0
    delta = int(round(k_factor * (score - expected)))
    if won and delta < 5:
        delta = 5
    if not won and delta > -5:
        delta = -5
    return delta


class Repository:
    """Data access layer for all PostgreSQL entities."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool
        self._settings_cache: Optional[Dict[str, Any]] = None
        self._settings_cache_at: float = 0.0

    # ------------------------------------------------------------------
    # SETTINGS (10s in-memory TTL cache, invalidated on write)
    # ------------------------------------------------------------------

    async def get_all_settings(self) -> Dict[str, Any]:
        import time

        now = time.monotonic()
        if self._settings_cache is not None and (now - self._settings_cache_at) < 10.0:
            return dict(self._settings_cache)
        rows = await self.pool.fetch("SELECT key, value FROM settings")
        result = {row["key"]: _decode_json(row["value"]) for row in rows}
        self._settings_cache = result
        self._settings_cache_at = now
        return dict(result)

    async def get_setting(self, key: str, default: Any = None) -> Any:
        settings = await self.get_all_settings()
        return settings.get(key, default)

    async def set_setting(self, key: str, value: Any, description: str = "") -> None:
        payload = json.dumps(value)
        await self.pool.execute(
            """
            INSERT INTO settings (key, value, description, updated_at)
            VALUES ($1, $2::jsonb, $3, NOW())
            ON CONFLICT (key) DO UPDATE
            SET value = EXCLUDED.value,
                updated_at = NOW()
            """,
            key,
            payload,
            description,
        )
        self._settings_cache = None

    async def toggle_setting(self, key: str, default: bool = True) -> bool:
        current = bool(await self.get_setting(key, default))
        new_value = not current
        await self.set_setting(key, new_value)
        return new_value

    async def get_drop_rates(self) -> Dict[str, float]:
        rates = await self.get_setting("drop_rates", DEFAULT_DROP_RATES)
        result: Dict[str, float] = {}
        for r in RARITY_ORDER:
            try:
                result[r] = max(0.0, float(rates.get(r, DEFAULT_DROP_RATES[r])))
            except (TypeError, ValueError, AttributeError):
                result[r] = DEFAULT_DROP_RATES[r]
        total = sum(result.values())
        if total <= 0:
            return dict(DEFAULT_DROP_RATES)
        return result

    # ------------------------------------------------------------------
    # USERS
    # ------------------------------------------------------------------

    async def get_user(self, user_id: int) -> Optional[asyncpg.Record]:
        return await self.pool.fetchrow("SELECT * FROM users WHERE id = $1", user_id)

    async def get_or_create_user(
        self,
        user_id: int,
        username: Optional[str],
        first_name: str,
        default_lang: str = "uz",
    ) -> Tuple[asyncpg.Record, bool]:
        """Returns (user_record, is_newly_created)."""
        lang = default_lang if default_lang in ("uz", "ru") else "uz"
        async with self.pool.acquire() as conn:
            existing = await conn.fetchrow("SELECT * FROM users WHERE id = $1", user_id)
            if existing is not None:
                last_act = existing["last_active_at"]
                if last_act is not None and last_act.tzinfo is None:
                    last_act = last_act.replace(tzinfo=timezone.utc)
                stale = last_act is None or (datetime.now(timezone.utc) - last_act).total_seconds() >= 60
                name_val = first_name or existing["first_name"]
                if not stale and existing["username"] == username and existing["first_name"] == name_val:
                    return existing, False
                row = await conn.fetchrow(
                    """
                    UPDATE users
                    SET username = $2,
                        first_name = $3,
                        last_active_at = NOW()
                    WHERE id = $1
                    RETURNING *
                    """,
                    user_id,
                    username,
                    name_val,
                )
                return row, False

            row = await conn.fetchrow(
                """
                INSERT INTO users (id, username, first_name, language)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (id) DO UPDATE
                SET username = EXCLUDED.username,
                    first_name = EXCLUDED.first_name,
                    last_active_at = NOW()
                RETURNING *
                """,
                user_id,
                username,
                first_name or "Player",
                lang,
            )
            return row, True

    async def touch_user_active(self, user_id: int) -> None:
        await self.pool.execute(
            "UPDATE users SET last_active_at = NOW() WHERE id = $1",
            user_id,
        )

    async def set_user_language(self, user_id: int, lang: str) -> None:
        if lang not in ("uz", "ru"):
            lang = "uz"
        await self.pool.execute(
            "UPDATE users SET language = $2, last_active_at = NOW() WHERE id = $1",
            user_id,
            lang,
        )

    async def find_user_by_identifier(self, identifier: str) -> Optional[asyncpg.Record]:
        cleaned = identifier.strip()
        if cleaned.startswith("@"):
            cleaned = cleaned[1:]
        if cleaned.isdigit():
            return await self.pool.fetchrow("SELECT * FROM users WHERE id = $1", int(cleaned))
        return await self.pool.fetchrow(
            "SELECT * FROM users WHERE LOWER(username) = LOWER($1)",
            cleaned,
        )

    async def is_user_vip(self, user: asyncpg.Record) -> bool:
        vip_until = user["vip_until"]
        if vip_until is None:
            return False
        now = datetime.now(timezone.utc)
        if vip_until.tzinfo is None:
            vip_until = vip_until.replace(tzinfo=timezone.utc)
        return vip_until > now

    async def adjust_currency(
        self,
        user_id: int,
        coins_delta: int = 0,
        gems_delta: int = 0,
        bonus_spins_delta: int = 0,
    ) -> Optional[asyncpg.Record]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("SELECT * FROM users WHERE id = $1 FOR UPDATE", user_id)
                if row is None:
                    return None
                new_coins = row["coins"] + coins_delta
                new_gems = row["gems"] + gems_delta
                new_spins = row["free_spins_bonus"] + bonus_spins_delta
                if new_coins < 0 or new_gems < 0 or new_spins < 0:
                    return None
                return await conn.fetchrow(
                    """
                    UPDATE users
                    SET coins = $2,
                        gems = $3,
                        free_spins_bonus = $4,
                        last_active_at = NOW()
                    WHERE id = $1
                    RETURNING *
                    """,
                    user_id,
                    new_coins,
                    new_gems,
                    new_spins,
                )

    async def grant_vip_days(self, user_id: int, days: int) -> asyncpg.Record:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("SELECT vip_until FROM users WHERE id = $1 FOR UPDATE", user_id)
                now = datetime.now(timezone.utc)
                base = now
                if row and row["vip_until"]:
                    existing = row["vip_until"]
                    if existing.tzinfo is None:
                        existing = existing.replace(tzinfo=timezone.utc)
                    if existing > now:
                        base = existing
                new_until = base + timedelta(days=days)
                return await conn.fetchrow(
                    "UPDATE users SET vip_until = $2 WHERE id = $1 RETURNING *",
                    user_id,
                    new_until,
                )

    async def set_user_ban(self, user_id: int, banned: bool, reason: Optional[str] = None) -> Optional[asyncpg.Record]:
        return await self.pool.fetchrow(
            "UPDATE users SET is_banned = $2, ban_reason = $3 WHERE id = $1 RETURNING *",
            user_id,
            banned,
            reason if banned else None,
        )

    async def get_all_active_user_ids(self) -> List[int]:
        rows = await self.pool.fetch("SELECT id FROM users WHERE is_banned = FALSE ORDER BY id")
        return [row["id"] for row in rows]

    async def apply_referral(
        self,
        referrer_id: int,
        referee_id: int,
        bonus_coins: int,
        bonus_spins: int,
    ) -> bool:
        if referrer_id == referee_id:
            return False
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                referee = await conn.fetchrow(
                    "SELECT id, referred_by FROM users WHERE id = $1 FOR UPDATE",
                    referee_id,
                )
                if referee is None or referee["referred_by"] is not None:
                    return False
                referrer = await conn.fetchrow(
                    "SELECT id FROM users WHERE id = $1 FOR UPDATE",
                    referrer_id,
                )
                if referrer is None:
                    return False
                existing = await conn.fetchval(
                    "SELECT 1 FROM referrals WHERE referee_id = $1",
                    referee_id,
                )
                if existing:
                    return False

                await conn.execute(
                    """
                    INSERT INTO referrals (referrer_id, referee_id, bonus_coins, bonus_spins)
                    VALUES ($1, $2, $3, $4)
                    """,
                    referrer_id,
                    referee_id,
                    bonus_coins,
                    bonus_spins,
                )
                await conn.execute(
                    """
                    UPDATE users
                    SET referred_by = $2,
                        coins = coins + $3,
                        free_spins_bonus = free_spins_bonus + $4
                    WHERE id = $1
                    """,
                    referee_id,
                    referrer_id,
                    bonus_coins,
                    bonus_spins,
                )
                await conn.execute(
                    """
                    UPDATE users
                    SET referrals_count = referrals_count + 1,
                        coins = coins + $2,
                        free_spins_bonus = free_spins_bonus + $3
                    WHERE id = $1
                    """,
                    referrer_id,
                    bonus_coins,
                    bonus_spins,
                )
                return True

    async def claim_daily_streak(self, user_id: int) -> Tuple[bool, int, int, int]:
        """Returns (claimed_now, streak_day, coins_reward, gems_reward)."""
        today = datetime.now(timezone.utc).date()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                user = await conn.fetchrow(
                    "SELECT streak_count, last_streak_claim FROM users WHERE id = $1 FOR UPDATE",
                    user_id,
                )
                if user is None:
                    return False, 0, 0, 0
                last_claim: Optional[date] = user["last_streak_claim"]
                if last_claim == today:
                    return False, user["streak_count"], 0, 0

                if last_claim == today - timedelta(days=1):
                    new_streak = (user["streak_count"] % 7) + 1
                else:
                    new_streak = 1

                coins_table = [80, 120, 160, 220, 300, 400, 650]
                gems_table = [0, 2, 3, 5, 8, 12, 25]
                coins_reward = coins_table[new_streak - 1]
                gems_reward = gems_table[new_streak - 1]

                await conn.execute(
                    """
                    UPDATE users
                    SET streak_count = $2,
                        last_streak_claim = $3,
                        coins = coins + $4,
                        gems = gems + $5
                    WHERE id = $1
                    """,
                    user_id,
                    new_streak,
                    today,
                    coins_reward,
                    gems_reward,
                )
                return True, new_streak, coins_reward, gems_reward

    # ------------------------------------------------------------------
    # CARDS CATALOG
    # ------------------------------------------------------------------

    async def upsert_card(
        self,
        *,
        name: str,
        anime_title: str,
        rarity: str,
        element: str,
        char_class: str,
        base_hp: int,
        base_atk: int,
        base_def: int,
        base_spd: int,
        description_uz: str = "",
        description_ru: str = "",
        image_url: Optional[str] = None,
        image_local: Optional[str] = None,
        mal_id: Optional[int] = None,
        external_key: Optional[str] = None,
        favorites: int = 0,
        source: str = "manual",
    ) -> asyncpg.Record:
        base_power = calc_power(base_hp, base_atk, base_def, base_spd)
        if mal_id is not None:
            return await self.pool.fetchrow(
                """
                INSERT INTO cards (
                    mal_id, external_key, name, anime_title, description_uz, description_ru,
                    rarity, element, char_class, base_hp, base_atk, base_def, base_spd, base_power,
                    image_url, image_local, favorites, source
                ) VALUES (
                    $1, $2, $3, $4, $5, $6,
                    $7, $8, $9, $10, $11, $12, $13, $14,
                    $15, $16, $17, $18
                )
                ON CONFLICT (mal_id) DO UPDATE SET
                    name = EXCLUDED.name,
                    anime_title = EXCLUDED.anime_title,
                    description_uz = CASE WHEN EXCLUDED.description_uz <> '' THEN EXCLUDED.description_uz ELSE cards.description_uz END,
                    description_ru = CASE WHEN EXCLUDED.description_ru <> '' THEN EXCLUDED.description_ru ELSE cards.description_ru END,
                    image_url = COALESCE(EXCLUDED.image_url, cards.image_url),
                    image_local = COALESCE(EXCLUDED.image_local, cards.image_local),
                    favorites = GREATEST(cards.favorites, EXCLUDED.favorites)
                RETURNING *
                """,
                mal_id, external_key, name, anime_title, description_uz, description_ru,
                rarity, element, char_class, base_hp, base_atk, base_def, base_spd, base_power,
                image_url, image_local, favorites, source,
            )
        if external_key is not None:
            return await self.pool.fetchrow(
                """
                INSERT INTO cards (
                    external_key, name, anime_title, description_uz, description_ru,
                    rarity, element, char_class, base_hp, base_atk, base_def, base_spd, base_power,
                    image_url, image_local, favorites, source
                ) VALUES (
                    $1, $2, $3, $4, $5,
                    $6, $7, $8, $9, $10, $11, $12, $13,
                    $14, $15, $16, $17
                )
                ON CONFLICT (external_key) DO UPDATE SET
                    name = EXCLUDED.name,
                    anime_title = EXCLUDED.anime_title,
                    image_url = COALESCE(EXCLUDED.image_url, cards.image_url),
                    image_local = COALESCE(EXCLUDED.image_local, cards.image_local)
                RETURNING *
                """,
                external_key, name, anime_title, description_uz, description_ru,
                rarity, element, char_class, base_hp, base_atk, base_def, base_spd, base_power,
                image_url, image_local, favorites, source,
            )
        return await self.pool.fetchrow(
            """
            INSERT INTO cards (
                name, anime_title, description_uz, description_ru,
                rarity, element, char_class, base_hp, base_atk, base_def, base_spd, base_power,
                image_url, image_local, favorites, source
            ) VALUES (
                $1, $2, $3, $4,
                $5, $6, $7, $8, $9, $10, $11, $12,
                $13, $14, $15, $16
            )
            RETURNING *
            """,
            name, anime_title, description_uz, description_ru,
            rarity, element, char_class, base_hp, base_atk, base_def, base_spd, base_power,
            image_url, image_local, favorites, source,
        )

    async def get_card(self, card_id: int) -> Optional[asyncpg.Record]:
        return await self.pool.fetchrow("SELECT * FROM cards WHERE id = $1", card_id)

    async def search_cards(self, query: str, limit: int = 10) -> List[asyncpg.Record]:
        if query.strip().isdigit():
            row = await self.get_card(int(query.strip()))
            return [row] if row else []
        pattern = f"%{query.strip()}%"
        return await self.pool.fetch(
            """
            SELECT * FROM cards
            WHERE is_active = TRUE AND (name ILIKE $1 OR anime_title ILIKE $1)
            ORDER BY base_power DESC
            LIMIT $2
            """,
            pattern,
            limit,
        )

    async def get_random_card_by_rarities(self, rarities: Sequence[str]) -> Optional[asyncpg.Record]:
        row = await self.pool.fetchrow(
            """
            SELECT * FROM cards
            WHERE is_active = TRUE AND rarity = ANY($1::text[])
            ORDER BY RANDOM()
            LIMIT 1
            """,
            list(rarities),
        )
        if row is not None:
            return row
        return await self.pool.fetchrow(
            "SELECT * FROM cards WHERE is_active = TRUE ORDER BY RANDOM() LIMIT 1"
        )

    async def count_active_cards(self) -> int:
        return int(await self.pool.fetchval("SELECT COUNT(*) FROM cards WHERE is_active = TRUE"))

    async def list_catalog_animes(self, limit: int = 24) -> List[str]:
        rows = await self.pool.fetch(
            """
            SELECT anime_title, COUNT(*) AS cnt
            FROM cards
            WHERE is_active = TRUE
            GROUP BY anime_title
            ORDER BY cnt DESC, anime_title ASC
            LIMIT $1
            """,
            limit,
        )
        return [row["anime_title"] for row in rows]

    # ------------------------------------------------------------------
    # USER CARDS (COLLECTION / INVENTORY / UPGRADE)
    # ------------------------------------------------------------------

    async def grant_card_to_user(
        self,
        user_id: int,
        card_id: int,
        stars: int = 1,
        quantity: int = 1,
        conn: Optional[asyncpg.Connection] = None,
    ) -> Tuple[asyncpg.Record, bool]:
        """Adds card (or increments duplicate count). Returns (user_card_row_with_card, is_duplicate)."""
        executor = conn if conn is not None else self.pool
        card = await executor.fetchrow("SELECT * FROM cards WHERE id = $1", card_id)
        if card is None:
            raise ValueError(f"Card {card_id} not found")
        stats = calc_star_stats(card["base_hp"], card["base_atk"], card["base_def"], card["base_spd"], stars)

        existing = await executor.fetchrow(
            "SELECT * FROM user_cards WHERE user_id = $1 AND card_id = $2 AND stars = $3",
            user_id,
            card_id,
            stars,
        )
        is_duplicate = existing is not None and existing["quantity"] > 0

        uc_row = await executor.fetchrow(
            """
            INSERT INTO user_cards (user_id, card_id, stars, quantity, hp, atk, def, spd, power)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            ON CONFLICT (user_id, card_id, stars) DO UPDATE SET
                quantity = user_cards.quantity + EXCLUDED.quantity,
                hp = EXCLUDED.hp,
                atk = EXCLUDED.atk,
                def = EXCLUDED.def,
                spd = EXCLUDED.spd,
                power = EXCLUDED.power,
                updated_at = NOW()
            RETURNING *
            """,
            user_id,
            card_id,
            stars,
            quantity,
            stats["hp"],
            stats["atk"],
            stats["def"],
            stats["spd"],
            stats["power"],
        )
        merged = dict(uc_row)
        merged.update({
            "name": card["name"],
            "anime_title": card["anime_title"],
            "description_uz": card["description_uz"],
            "description_ru": card["description_ru"],
            "rarity": card["rarity"],
            "element": card["element"],
            "char_class": card["char_class"],
            "image_url": card["image_url"],
            "image_local": card["image_local"],
        })
        return merged, is_duplicate  # type: ignore[return-value]

    async def get_user_card_detail(self, user_card_id: int, user_id: Optional[int] = None) -> Optional[asyncpg.Record]:
        if user_id is not None:
            return await self.pool.fetchrow(
                """
                SELECT uc.*, c.name, c.anime_title, c.description_uz, c.description_ru,
                       c.rarity, c.element, c.char_class, c.base_hp, c.base_atk, c.base_def, c.base_spd,
                       c.image_url, c.image_local,
                       (SELECT slot FROM user_decks ud WHERE ud.user_card_id = uc.id LIMIT 1) AS deck_slot
                FROM user_cards uc
                JOIN cards c ON c.id = uc.card_id
                WHERE uc.id = $1 AND uc.user_id = $2 AND uc.quantity > 0
                """,
                user_card_id,
                user_id,
            )
        return await self.pool.fetchrow(
            """
            SELECT uc.*, c.name, c.anime_title, c.description_uz, c.description_ru,
                   c.rarity, c.element, c.char_class, c.base_hp, c.base_atk, c.base_def, c.base_spd,
                   c.image_url, c.image_local,
                   (SELECT slot FROM user_decks ud WHERE ud.user_card_id = uc.id LIMIT 1) AS deck_slot
            FROM user_cards uc
            JOIN cards c ON c.id = uc.card_id
            WHERE uc.id = $1 AND uc.quantity > 0
            """,
            user_card_id,
        )

    async def list_user_cards(
        self,
        user_id: int,
        *,
        rarity: Optional[str] = None,
        stars: Optional[int] = None,
        anime: Optional[str] = None,
        sort_by: str = "power",
        page: int = 1,
        per_page: int = 6,
    ) -> Tuple[List[asyncpg.Record], int]:
        conditions = ["uc.user_id = $1", "uc.quantity > 0"]
        params: List[Any] = [user_id]
        idx = 2

        if rarity and rarity in RARITY_ORDER:
            conditions.append(f"c.rarity = ${idx}")
            params.append(rarity)
            idx += 1
        if stars and 1 <= stars <= 5:
            conditions.append(f"uc.stars = ${idx}")
            params.append(stars)
            idx += 1
        if anime:
            conditions.append(f"LOWER(c.anime_title) = LOWER(${idx})")
            params.append(anime)
            idx += 1

        where_sql = " AND ".join(conditions)
        order_sql = {
            "power": "uc.power DESC, uc.stars DESC, uc.id DESC",
            "rarity": """
                CASE c.rarity
                    WHEN 'mythic' THEN 5
                    WHEN 'legendary' THEN 4
                    WHEN 'epic' THEN 3
                    WHEN 'rare' THEN 2
                    ELSE 1
                END DESC, uc.power DESC
            """,
            "newest": "uc.updated_at DESC, uc.id DESC",
            "stars": "uc.stars DESC, uc.power DESC",
        }.get(sort_by, "uc.power DESC, uc.stars DESC, uc.id DESC")

        total = int(
            await self.pool.fetchval(
                f"SELECT COUNT(*) FROM user_cards uc JOIN cards c ON c.id = uc.card_id WHERE {where_sql}",
                *params,
            )
        )
        offset = max(0, (page - 1) * per_page)
        rows = await self.pool.fetch(
            f"""
            SELECT uc.*, c.name, c.anime_title, c.rarity, c.element, c.char_class,
                   c.image_url, c.image_local,
                   (SELECT slot FROM user_decks ud WHERE ud.user_card_id = uc.id LIMIT 1) AS deck_slot
            FROM user_cards uc
            JOIN cards c ON c.id = uc.card_id
            WHERE {where_sql}
            ORDER BY {order_sql}
            LIMIT ${idx} OFFSET ${idx + 1}
            """,
            *params,
            per_page,
            offset,
        )
        return rows, total

    async def list_user_animes(self, user_id: int) -> List[str]:
        rows = await self.pool.fetch(
            """
            SELECT DISTINCT c.anime_title
            FROM user_cards uc
            JOIN cards c ON c.id = uc.card_id
            WHERE uc.user_id = $1 AND uc.quantity > 0
            ORDER BY c.anime_title ASC
            LIMIT 24
            """,
            user_id,
        )
        return [row["anime_title"] for row in rows]

    async def upgrade_user_card(self, user_id: int, user_card_id: int) -> Tuple[str, Optional[Dict[str, Any]]]:
        """
        Upgrades a card from star S -> S+1 consuming 3 duplicates + Coins.
        User must have quantity >= 4 (1 base + 3 duplicates).
        Returns (status_code, upgraded_card_dict_or_None).
        status_code: 'ok', 'not_found', 'max_star', 'not_enough_dupes', 'not_enough_coins'.
        """
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                uc = await conn.fetchrow(
                    """
                    SELECT uc.*, c.name, c.anime_title, c.rarity, c.element, c.char_class,
                           c.base_hp, c.base_atk, c.base_def, c.base_spd,
                           c.image_url, c.image_local, c.description_uz, c.description_ru
                    FROM user_cards uc
                    JOIN cards c ON c.id = uc.card_id
                    WHERE uc.id = $1 AND uc.user_id = $2
                    FOR UPDATE OF uc
                    """,
                    user_card_id,
                    user_id,
                )
                if uc is None or uc["quantity"] <= 0:
                    return "not_found", None
                stars = int(uc["stars"])
                if stars >= 5:
                    return "max_star", None
                needed_total = STAR_UPGRADE_DUPLICATES  # 3 total copies merge into 1 card of (stars + 1)
                if int(uc["quantity"]) < needed_total:
                    return "not_enough_dupes", None

                coin_cost = STAR_UPGRADE_COINS[stars]
                user = await conn.fetchrow("SELECT coins FROM users WHERE id = $1 FOR UPDATE", user_id)
                if user is None or user["coins"] < coin_cost:
                    return "not_enough_coins", None

                await conn.execute(
                    "UPDATE users SET coins = coins - $2 WHERE id = $1",
                    user_id,
                    coin_cost,
                )
                new_old_qty = int(uc["quantity"]) - needed_total
                await conn.execute(
                    "UPDATE user_cards SET quantity = $2, updated_at = NOW() WHERE id = $1",
                    uc["id"],
                    new_old_qty,
                )
                upgraded, _ = await self.grant_card_to_user(
                    user_id=user_id,
                    card_id=uc["card_id"],
                    stars=stars + 1,
                    quantity=1,
                    conn=conn,
                )
                # If the old row reached 0 quantity and was inside a deck slot, move slot to upgraded card (if not already in deck)
                if new_old_qty == 0:
                    old_slot = await conn.fetchval(
                        "SELECT slot FROM user_decks WHERE user_id = $1 AND user_card_id = $2",
                        user_id,
                        uc["id"],
                    )
                    if old_slot is not None:
                        already_in_deck = await conn.fetchval(
                            "SELECT 1 FROM user_decks WHERE user_id = $1 AND user_card_id = $2",
                            user_id,
                            upgraded["id"],
                        )
                        if already_in_deck:
                            await conn.execute(
                                "DELETE FROM user_decks WHERE user_id = $1 AND slot = $2",
                                user_id,
                                old_slot,
                            )
                        else:
                            await conn.execute(
                                "UPDATE user_decks SET user_card_id = $3, updated_at = NOW() WHERE user_id = $1 AND slot = $2",
                                user_id,
                                old_slot,
                                upgraded["id"],
                            )
                upgraded["coin_cost"] = coin_cost
                return "ok", dict(upgraded)

    async def sell_duplicate_card(self, user_id: int, user_card_id: int) -> Tuple[str, int]:
        """Sells 1 duplicate copy (requires quantity >= 2 so the card remains owned). Returns (status, coins_earned)."""
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                uc = await conn.fetchrow(
                    """
                    SELECT uc.*, c.rarity
                    FROM user_cards uc
                    JOIN cards c ON c.id = uc.card_id
                    WHERE uc.id = $1 AND uc.user_id = $2
                    FOR UPDATE OF uc
                    """,
                    user_card_id,
                    user_id,
                )
                if uc is None or uc["quantity"] <= 0:
                    return "not_found", 0
                if uc["quantity"] < 2:
                    return "no_duplicate", 0
                coins_earned = int(RARITY_SELL_COINS.get(uc["rarity"], 40) * (1 + 0.35 * (uc["stars"] - 1)))
                await conn.execute(
                    "UPDATE user_cards SET quantity = quantity - 1, updated_at = NOW() WHERE id = $1",
                    uc["id"],
                )
                await conn.execute(
                    "UPDATE users SET coins = coins + $2 WHERE id = $1",
                    user_id,
                    coins_earned,
                )
                return "ok", coins_earned

    # ------------------------------------------------------------------
    # DECKS
    # ------------------------------------------------------------------

    async def get_user_deck(self, user_id: int) -> List[Dict[str, Any]]:
        rows = await self.pool.fetch(
            """
            SELECT ud.slot, uc.id AS user_card_id, uc.card_id, uc.stars, uc.quantity,
                   uc.hp, uc.atk, uc.def, uc.spd, uc.power,
                   c.name, c.anime_title, c.rarity, c.element, c.char_class,
                   c.image_url, c.image_local
            FROM user_decks ud
            JOIN user_cards uc ON uc.id = ud.user_card_id
            JOIN cards c ON c.id = uc.card_id
            WHERE ud.user_id = $1 AND uc.quantity > 0
            ORDER BY ud.slot ASC
            """,
            user_id,
        )
        return [dict(r) for r in rows]

    async def set_deck_slot(self, user_id: int, slot: int, user_card_id: int) -> str:
        if slot not in (1, 2, 3):
            return "invalid_slot"
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                uc = await conn.fetchrow(
                    "SELECT id FROM user_cards WHERE id = $1 AND user_id = $2 AND quantity > 0",
                    user_card_id,
                    user_id,
                )
                if uc is None:
                    return "not_found"
                # Remove if already placed in another slot
                await conn.execute(
                    "DELETE FROM user_decks WHERE user_id = $1 AND user_card_id = $2",
                    user_id,
                    user_card_id,
                )
                await conn.execute(
                    """
                    INSERT INTO user_decks (user_id, slot, user_card_id, updated_at)
                    VALUES ($1, $2, $3, NOW())
                    ON CONFLICT (user_id, slot) DO UPDATE
                    SET user_card_id = EXCLUDED.user_card_id,
                        updated_at = NOW()
                    """,
                    user_id,
                    slot,
                    user_card_id,
                )
                return "ok"

    async def remove_deck_slot(self, user_id: int, slot: int) -> None:
        await self.pool.execute(
            "DELETE FROM user_decks WHERE user_id = $1 AND slot = $2",
            user_id,
            slot,
        )

    async def auto_fill_deck(self, user_id: int) -> List[Dict[str, Any]]:
        """Fills deck slots 1..3 with the user's highest-power owned cards."""
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                top = await conn.fetch(
                    """
                    SELECT id FROM user_cards
                    WHERE user_id = $1 AND quantity > 0
                    ORDER BY power DESC, stars DESC
                    LIMIT 3
                    """,
                    user_id,
                )
                await conn.execute("DELETE FROM user_decks WHERE user_id = $1", user_id)
                for slot, row in enumerate(top, start=1):
                    await conn.execute(
                        "INSERT INTO user_decks (user_id, slot, user_card_id) VALUES ($1, $2, $3)",
                        user_id,
                        slot,
                        row["id"],
                    )
        return await self.get_user_deck(user_id)

    # ------------------------------------------------------------------
    # CHEST LOGS & GACHA RECORDING
    # ------------------------------------------------------------------

    async def record_chest_opening(
        self,
        *,
        user_id: int,
        chest_type: str,
        card_id: int,
        rarity: str,
        was_pity: bool,
        new_pity_counter: int,
        cost_coins: int = 0,
        cost_gems: int = 0,
        cost_stars: int = 0,
        use_free_cooldown: bool = False,
        use_bonus_spin: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], bool]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                user = await conn.fetchrow("SELECT * FROM users WHERE id = $1 FOR UPDATE", user_id)
                if user is None:
                    return None, False

                if cost_coins > 0 and user["coins"] < cost_coins:
                    raise ValueError("insufficient_coins")
                if cost_gems > 0 and user["gems"] < cost_gems:
                    raise ValueError("insufficient_gems")
                if use_bonus_spin and user["free_spins_bonus"] <= 0:
                    raise ValueError("no_bonus_spin")

                await conn.execute(
                    """
                    UPDATE users
                    SET coins = coins - $2,
                        gems = gems - $3,
                        chests_opened = chests_opened + 1,
                        pity_counter = $4,
                        free_spins_bonus = free_spins_bonus - $5,
                        last_free_spin_at = CASE WHEN $6 THEN NOW() ELSE last_free_spin_at END,
                        last_active_at = NOW()
                    WHERE id = $1
                    """,
                    user_id,
                    cost_coins,
                    cost_gems,
                    new_pity_counter,
                    1 if use_bonus_spin else 0,
                    use_free_cooldown,
                )

                user_card, is_duplicate = await self.grant_card_to_user(
                    user_id=user_id,
                    card_id=card_id,
                    stars=1,
                    quantity=1,
                    conn=conn,
                )
                await conn.execute(
                    """
                    INSERT INTO chest_logs (user_id, chest_type, card_id, rarity, was_pity, cost_coins, cost_gems, cost_stars)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                    """,
                    user_id,
                    chest_type,
                    card_id,
                    rarity,
                    was_pity,
                    cost_coins,
                    cost_gems,
                    cost_stars,
                )
                return dict(user_card), is_duplicate

    # ------------------------------------------------------------------
    # ARENA / BATTLES / PVP
    # ------------------------------------------------------------------

    async def save_battle_result(
        self,
        *,
        mode: str,
        player1_id: int,
        player2_id: Optional[int],
        winner_id: Optional[int],
        p1_elo_delta: int,
        p2_elo_delta: int,
        coins_reward: int,
        gems_reward: int,
        turns_count: int,
        battle_log: List[Dict[str, Any]],
        p1_won: bool,
        p2_coins_reward: int = 0,
        p2_gems_reward: int = 0,
    ) -> int:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                battle_id = await conn.fetchval(
                    """
                    INSERT INTO battles (
                        mode, player1_id, player2_id, winner_id,
                        p1_elo_delta, p2_elo_delta, coins_reward, gems_reward,
                        turns_count, battle_log
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb)
                    RETURNING id
                    """,
                    mode,
                    player1_id,
                    player2_id,
                    winner_id,
                    p1_elo_delta,
                    p2_elo_delta,
                    coins_reward,
                    gems_reward,
                    turns_count,
                    json.dumps(battle_log),
                )

                if mode == "pve":
                    await conn.execute(
                        """
                        UPDATE users
                        SET wins_pve = wins_pve + $2,
                            losses_pve = losses_pve + $3,
                            coins = coins + $4,
                            gems = gems + $5,
                            last_active_at = NOW()
                        WHERE id = $1
                        """,
                        player1_id,
                        1 if p1_won else 0,
                        0 if p1_won else 1,
                        coins_reward,
                        gems_reward,
                    )
                else:
                    await conn.execute(
                        """
                        UPDATE users
                        SET elo = GREATEST(0, elo + $2),
                            wins_pvp = wins_pvp + $3,
                            losses_pvp = losses_pvp + $4,
                            coins = coins + $5,
                            gems = gems + $6,
                            last_active_at = NOW()
                        WHERE id = $1
                        """,
                        player1_id,
                        p1_elo_delta,
                        1 if p1_won else 0,
                        0 if p1_won else 1,
                        coins_reward,
                        gems_reward,
                    )
                    if player2_id is not None and mode == "pvp_live":
                        p2_won = winner_id == player2_id
                        await conn.execute(
                            """
                            UPDATE users
                            SET elo = GREATEST(0, elo + $2),
                                wins_pvp = wins_pvp + $3,
                                losses_pvp = losses_pvp + $4,
                                coins = coins + $5,
                                gems = gems + $6,
                                last_active_at = NOW()
                            WHERE id = $1
                            """,
                            player2_id,
                            p2_elo_delta,
                            1 if p2_won else 0,
                            0 if p2_won else 1,
                            p2_coins_reward,
                            p2_gems_reward,
                        )
                return int(battle_id)

    async def find_pvp_opponent_deck(self, user_id: int, user_elo: int) -> Optional[Tuple[asyncpg.Record, List[Dict[str, Any]]]]:
        """Finds another real player with a full 3-card deck closest in ELO."""
        opponent = await self.pool.fetchrow(
            """
            SELECT u.*
            FROM users u
            JOIN user_decks ud ON ud.user_id = u.id
            WHERE u.id <> $1 AND u.is_banned = FALSE
            GROUP BY u.id
            HAVING COUNT(ud.slot) = 3
            ORDER BY ABS(u.elo - $2) ASC, RANDOM()
            LIMIT 1
            """,
            user_id,
            user_elo,
        )
        if opponent is None:
            return None
        deck = await self.get_user_deck(opponent["id"])
        if len(deck) < 3:
            return None
        return opponent, deck

    async def join_pvp_queue(self, user_id: int, elo: int, deck_power: int) -> Optional[asyncpg.Record]:
        """Adds user to pvp_queue or immediately returns a waiting opponent (atomically removing both)."""
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                # Prune stale queue entries older than 3 minutes
                await conn.execute(
                    "DELETE FROM pvp_queue WHERE joined_at < NOW() - INTERVAL '3 minutes'"
                )
                opponent_row = await conn.fetchrow(
                    """
                    SELECT q.user_id, u.first_name, u.username, u.elo, u.language
                    FROM pvp_queue q
                    JOIN users u ON u.id = q.user_id
                    WHERE q.user_id <> $1 AND u.is_banned = FALSE
                    ORDER BY ABS(q.elo - $2) ASC, q.joined_at ASC
                    LIMIT 1
                    FOR UPDATE OF q SKIP LOCKED
                    """,
                    user_id,
                    elo,
                )
                if opponent_row is not None:
                    await conn.execute(
                        "DELETE FROM pvp_queue WHERE user_id IN ($1, $2)",
                        user_id,
                        opponent_row["user_id"],
                    )
                    return opponent_row
                await conn.execute(
                    """
                    INSERT INTO pvp_queue (user_id, elo, deck_power, joined_at)
                    VALUES ($1, $2, $3, NOW())
                    ON CONFLICT (user_id) DO UPDATE
                    SET elo = EXCLUDED.elo, deck_power = EXCLUDED.deck_power, joined_at = NOW()
                    """,
                    user_id,
                    elo,
                    deck_power,
                )
                return None

    async def leave_pvp_queue(self, user_id: int) -> None:
        await self.pool.execute("DELETE FROM pvp_queue WHERE user_id = $1", user_id)

    # ------------------------------------------------------------------
    # MARKETPLACE
    # ------------------------------------------------------------------

    async def create_market_listing(
        self,
        seller_id: int,
        user_card_id: int,
        currency: str,
        price: int,
    ) -> Tuple[str, Optional[int]]:
        if currency not in ("coins", "gems") or price <= 0:
            return "invalid_price", None
        commission_pct = float(await self.get_setting("marketplace_commission_pct", 5.0))
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                uc = await conn.fetchrow(
                    "SELECT * FROM user_cards WHERE id = $1 AND user_id = $2 FOR UPDATE",
                    user_card_id,
                    seller_id,
                )
                if uc is None or uc["quantity"] <= 0:
                    return "not_found", None
                in_deck = await conn.fetchval(
                    "SELECT 1 FROM user_decks WHERE user_id = $1 AND user_card_id = $2",
                    seller_id,
                    user_card_id,
                )
                # Cannot leave a deck slot empty if quantity == 1
                if in_deck and uc["quantity"] <= 1:
                    return "in_deck", None

                await conn.execute(
                    "UPDATE user_cards SET quantity = quantity - 1, updated_at = NOW() WHERE id = $1",
                    uc["id"],
                )
                listing_id = await conn.fetchval(
                    """
                    INSERT INTO marketplace_listings (seller_id, card_id, stars, currency, price, commission_pct)
                    VALUES ($1, $2, $3, $4, $5, $6)
                    RETURNING id
                    """,
                    seller_id,
                    uc["card_id"],
                    uc["stars"],
                    currency,
                    price,
                    commission_pct,
                )
                return "ok", int(listing_id)

    async def list_market_listings(
        self,
        *,
        currency: Optional[str] = None,
        seller_id: Optional[int] = None,
        page: int = 1,
        per_page: int = 5,
    ) -> Tuple[List[asyncpg.Record], int]:
        conditions = ["m.status = 'active'"]
        params: List[Any] = []
        idx = 1
        if currency in ("coins", "gems"):
            conditions.append(f"m.currency = ${idx}")
            params.append(currency)
            idx += 1
        if seller_id is not None:
            conditions.append(f"m.seller_id = ${idx}")
            params.append(seller_id)
            idx += 1
        where_sql = " AND ".join(conditions)
        total = int(await self.pool.fetchval(f"SELECT COUNT(*) FROM marketplace_listings m WHERE {where_sql}", *params))
        offset = max(0, (page - 1) * per_page)
        rows = await self.pool.fetch(
            f"""
            SELECT m.*, c.name, c.anime_title, c.rarity, c.element, c.char_class,
                   u.first_name AS seller_name, u.username AS seller_username
            FROM marketplace_listings m
            JOIN cards c ON c.id = m.card_id
            JOIN users u ON u.id = m.seller_id
            WHERE {where_sql}
            ORDER BY m.created_at DESC
            LIMIT ${idx} OFFSET ${idx + 1}
            """,
            *params,
            per_page,
            offset,
        )
        return rows, total

    async def get_market_listing(self, listing_id: int) -> Optional[asyncpg.Record]:
        return await self.pool.fetchrow(
            """
            SELECT m.*, c.name, c.anime_title, c.rarity, c.element, c.char_class,
                   c.base_hp, c.base_atk, c.base_def, c.base_spd,
                   u.first_name AS seller_name, u.username AS seller_username
            FROM marketplace_listings m
            JOIN cards c ON c.id = m.card_id
            JOIN users u ON u.id = m.seller_id
            WHERE m.id = $1
            """,
            listing_id,
        )

    async def buy_market_listing(self, buyer_id: int, listing_id: int) -> Tuple[str, Optional[Dict[str, Any]]]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                listing = await conn.fetchrow(
                    "SELECT * FROM marketplace_listings WHERE id = $1 FOR UPDATE",
                    listing_id,
                )
                if listing is None or listing["status"] != "active":
                    return "not_available", None
                if listing["seller_id"] == buyer_id:
                    return "own_listing", None

                buyer = await conn.fetchrow("SELECT * FROM users WHERE id = $1 FOR UPDATE", buyer_id)
                if buyer is None:
                    return "buyer_not_found", None

                price = int(listing["price"])
                currency = listing["currency"]
                if currency == "coins" and buyer["coins"] < price:
                    return "insufficient_funds", None
                if currency == "gems" and buyer["gems"] < price:
                    return "insufficient_funds", None

                commission = int(math.floor(price * float(listing["commission_pct"]) / 100.0))
                seller_payout = max(0, price - commission)

                if currency == "coins":
                    await conn.execute("UPDATE users SET coins = coins - $2 WHERE id = $1", buyer_id, price)
                    await conn.execute(
                        "UPDATE users SET coins = coins + $2, market_sales_count = market_sales_count + 1 WHERE id = $1",
                        listing["seller_id"],
                        seller_payout,
                    )
                else:
                    await conn.execute("UPDATE users SET gems = gems - $2 WHERE id = $1", buyer_id, price)
                    await conn.execute(
                        "UPDATE users SET gems = gems + $2, market_sales_count = market_sales_count + 1 WHERE id = $1",
                        listing["seller_id"],
                        seller_payout,
                    )

                await conn.execute(
                    """
                    UPDATE marketplace_listings
                    SET status = 'sold', buyer_id = $2, sold_at = NOW()
                    WHERE id = $1
                    """,
                    listing_id,
                    buyer_id,
                )
                card, _ = await self.grant_card_to_user(
                    user_id=buyer_id,
                    card_id=listing["card_id"],
                    stars=int(listing["stars"]),
                    quantity=1,
                    conn=conn,
                )
                return "ok", {
                    "listing_id": listing_id,
                    "seller_id": listing["seller_id"],
                    "currency": currency,
                    "price": price,
                    "commission": commission,
                    "seller_payout": seller_payout,
                    "card": dict(card),
                }

    async def cancel_market_listing(self, user_id: int, listing_id: int) -> str:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                listing = await conn.fetchrow(
                    "SELECT * FROM marketplace_listings WHERE id = $1 FOR UPDATE",
                    listing_id,
                )
                if listing is None or listing["status"] != "active":
                    return "not_available"
                if listing["seller_id"] != user_id:
                    return "forbidden"
                await conn.execute(
                    "UPDATE marketplace_listings SET status = 'cancelled' WHERE id = $1",
                    listing_id,
                )
                await self.grant_card_to_user(
                    user_id=user_id,
                    card_id=listing["card_id"],
                    stars=int(listing["stars"]),
                    quantity=1,
                    conn=conn,
                )
                return "ok"

    # ------------------------------------------------------------------
    # TELEGRAM STARS PAYMENTS
    # ------------------------------------------------------------------

    async def record_payment(
        self,
        *,
        user_id: int,
        product_id: str,
        amount_stars: int,
        telegram_payment_charge_id: str,
        provider_payment_charge_id: str,
        payload: str,
    ) -> bool:
        """Returns True if inserted (new payment), False if duplicate charge_id."""
        res = await self.pool.execute(
            """
            INSERT INTO payments (
                user_id, product_id, currency, amount_stars,
                telegram_payment_charge_id, provider_payment_charge_id, payload
            ) VALUES ($1, $2, 'XTR', $3, $4, $5, $6)
            ON CONFLICT (telegram_payment_charge_id) DO NOTHING
            """,
            user_id,
            product_id,
            amount_stars,
            telegram_payment_charge_id,
            provider_payment_charge_id or "",
            payload,
        )
        return res.endswith("1")

    # ------------------------------------------------------------------
    # DAILY QUESTS
    # ------------------------------------------------------------------

    async def ensure_daily_quests(self, user_id: int, quest_defs: List[Dict[str, Any]]) -> List[asyncpg.Record]:
        today = datetime.now(timezone.utc).date()
        async with self.pool.acquire() as conn:
            for q in quest_defs:
                await conn.execute(
                    """
                    INSERT INTO user_daily_quests (
                        user_id, quest_date, quest_code, target, reward_coins, reward_gems
                    ) VALUES ($1, $2, $3, $4, $5, $6)
                    ON CONFLICT (user_id, quest_date, quest_code) DO NOTHING
                    """,
                    user_id,
                    today,
                    q["code"],
                    q["target"],
                    q["reward_coins"],
                    q["reward_gems"],
                )
            return await conn.fetch(
                """
                SELECT * FROM user_daily_quests
                WHERE user_id = $1 AND quest_date = $2
                ORDER BY id ASC
                """,
                user_id,
                today,
            )

    async def increment_quest(self, user_id: int, quest_code: str, amount: int = 1) -> None:
        today = datetime.now(timezone.utc).date()
        await self.pool.execute(
            """
            UPDATE user_daily_quests
            SET progress = LEAST(target, progress + $4)
            WHERE user_id = $1 AND quest_date = $2 AND quest_code = $3 AND claimed = FALSE
            """,
            user_id,
            today,
            quest_code,
            amount,
        )

    async def claim_quest(self, user_id: int, quest_code: str) -> Tuple[str, int, int]:
        today = datetime.now(timezone.utc).date()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                q = await conn.fetchrow(
                    """
                    SELECT * FROM user_daily_quests
                    WHERE user_id = $1 AND quest_date = $2 AND quest_code = $3
                    FOR UPDATE
                    """,
                    user_id,
                    today,
                    quest_code,
                )
                if q is None:
                    return "not_found", 0, 0
                if q["claimed"]:
                    return "already_claimed", 0, 0
                if q["progress"] < q["target"]:
                    return "not_complete", 0, 0
                await conn.execute(
                    "UPDATE user_daily_quests SET claimed = TRUE WHERE id = $1",
                    q["id"],
                )
                await conn.execute(
                    "UPDATE users SET coins = coins + $2, gems = gems + $3 WHERE id = $1",
                    user_id,
                    q["reward_coins"],
                    q["reward_gems"],
                )
                return "ok", int(q["reward_coins"]), int(q["reward_gems"])

    # ------------------------------------------------------------------
    # LEADERBOARDS
    # ------------------------------------------------------------------

    async def get_leaderboard_elo(self, limit: int = 10) -> List[asyncpg.Record]:
        return await self.pool.fetch(
            """
            SELECT id, first_name, username, elo AS score, wins_pvp, losses_pvp
            FROM users
            WHERE is_banned = FALSE
            ORDER BY elo DESC, wins_pvp DESC
            LIMIT $1
            """,
            limit,
        )

    async def get_leaderboard_deck_power(self, limit: int = 10) -> List[asyncpg.Record]:
        return await self.pool.fetch(
            """
            SELECT u.id, u.first_name, u.username, COALESCE(SUM(uc.power), 0) AS score
            FROM users u
            JOIN user_decks ud ON ud.user_id = u.id
            JOIN user_cards uc ON uc.id = ud.user_card_id
            WHERE u.is_banned = FALSE AND uc.quantity > 0
            GROUP BY u.id
            ORDER BY score DESC
            LIMIT $1
            """,
            limit,
        )

    async def get_leaderboard_collection(self, limit: int = 10) -> List[asyncpg.Record]:
        return await self.pool.fetch(
            """
            SELECT u.id, u.first_name, u.username,
                   COUNT(uc.id) AS score,
                   COALESCE(SUM(uc.quantity), 0) AS total_copies
            FROM users u
            JOIN user_cards uc ON uc.user_id = u.id
            WHERE u.is_banned = FALSE AND uc.quantity > 0
            GROUP BY u.id
            ORDER BY score DESC, total_copies DESC
            LIMIT $1
            """,
            limit,
        )

    # ------------------------------------------------------------------
    # ADMIN STATISTICS
    # ------------------------------------------------------------------

    async def get_admin_stats(self) -> Dict[str, Any]:
        row = await self.pool.fetchrow(
            """
            SELECT
                (SELECT COUNT(*) FROM users) AS total_users,
                (SELECT COUNT(*) FROM users WHERE last_active_at >= CURRENT_DATE) AS active_today,
                (SELECT COUNT(*) FROM chest_logs) AS total_chests,
                (SELECT COALESCE(SUM(quantity), 0) FROM user_cards WHERE quantity > 0) AS total_owned_cards,
                (SELECT COUNT(*) FROM cards WHERE is_active = TRUE) AS catalog_cards,
                (SELECT COALESCE(SUM(amount_stars), 0) FROM payments WHERE status = 'completed') AS total_stars,
                (SELECT COALESCE(SUM(price), 0) FROM marketplace_listings WHERE status = 'sold' AND currency = 'coins') AS market_coins,
                (SELECT COALESCE(SUM(price), 0) FROM marketplace_listings WHERE status = 'sold' AND currency = 'gems') AS market_gems,
                (SELECT COUNT(*) FROM battles) AS total_battles,
                (SELECT COUNT(*) FROM marketplace_listings WHERE status = 'active') AS active_listings
            """
        )
        return dict(row) if row else {}

    async def get_user_summary_counts(self, user_id: int) -> Dict[str, int]:
        row = await self.pool.fetchrow(
            """
            SELECT
                COUNT(id) AS unique_cards,
                COALESCE(SUM(quantity), 0) AS total_copies
            FROM user_cards
            WHERE user_id = $1 AND quantity > 0
            """,
            user_id,
        )
        deck_power = await self.pool.fetchval(
            """
            SELECT COALESCE(SUM(uc.power), 0)
            FROM user_decks ud
            JOIN user_cards uc ON uc.id = ud.user_card_id
            WHERE ud.user_id = $1 AND uc.quantity > 0
            """,
            user_id,
        )
        return {
            "unique_cards": int(row["unique_cards"]) if row else 0,
            "total_copies": int(row["total_copies"]) if row else 0,
            "deck_power": int(deck_power or 0),
        }
