from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import asyncpg

from config import BP_MAX_LEVEL, BP_XP_PER_LEVEL, TOWER_WEEKLY_REWARDS
from database.repositories import Repository


def current_week_key(now: Optional[datetime] = None) -> str:
    dt = now or datetime.now(timezone.utc)
    iso = dt.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _decode_json_list(value: Any) -> List[Any]:
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
    return list(value) if isinstance(value, (list, tuple)) else []


class Phase2Repository:
    """Data access layer for Phase 2 modules: Tower, Expeditions, Battle Pass, Trade, Auction, Achievements, Banners, Promo."""

    def __init__(self, base: Repository) -> None:
        self.base = base
        self.pool: asyncpg.Pool = base.pool

    # ------------------------------------------------------------------
    # PROFILE HELPERS
    # ------------------------------------------------------------------

    async def get_strongest_user_card(self, user_id: int) -> Optional[Dict[str, Any]]:
        row = await self.pool.fetchrow(
            """
            SELECT uc.*, c.name, c.anime_title, c.rarity, c.element, c.char_class,
                   c.image_url, c.image_local
            FROM user_cards uc
            JOIN cards c ON c.id = uc.card_id
            WHERE uc.user_id = $1 AND uc.quantity > 0
            ORDER BY uc.power DESC, uc.stars DESC
            LIMIT 1
            """,
            user_id,
        )
        return dict(row) if row else None

    async def get_user_unique_catalog_pct(self, user_id: int) -> float:
        total_catalog = int(await self.pool.fetchval("SELECT COUNT(*) FROM cards WHERE is_active = TRUE"))
        if total_catalog == 0:
            return 0.0
        owned_distinct = int(
            await self.pool.fetchval(
                "SELECT COUNT(DISTINCT card_id) FROM user_cards WHERE user_id = $1 AND quantity > 0",
                user_id,
            )
        )
        return round((owned_distinct / total_catalog) * 100.0, 1)

    # ------------------------------------------------------------------
    # 1. ENDLESS TOWER
    # ------------------------------------------------------------------

    async def get_tower_progress(self, user_id: int) -> Dict[str, Any]:
        wk = current_week_key()
        row = await self.pool.fetchrow(
            """
            INSERT INTO tower_progress (user_id, highest_floor, current_floor, weekly_floor, week_key)
            VALUES ($1, 0, 1, 0, $2)
            ON CONFLICT (user_id) DO UPDATE SET
                weekly_floor = CASE WHEN tower_progress.week_key <> $2 THEN 0 ELSE tower_progress.weekly_floor END,
                week_key = $2
            RETURNING *
            """,
            user_id,
            wk,
        )
        return dict(row)

    async def record_tower_clear(
        self,
        user_id: int,
        floor: int,
        reward_coins: int,
        reward_gems: int,
        reward_spins: int,
    ) -> Tuple[bool, Optional[Dict[str, Any]]]:
        """Marks floor cleared, grants one-time rewards (and boss Epic/Legendary card on every 10th floor)."""
        wk = current_week_key()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                prog = await conn.fetchrow(
                    """
                    INSERT INTO tower_progress (user_id, highest_floor, current_floor, weekly_floor, week_key)
                    VALUES ($1, 0, 1, 0, $2)
                    ON CONFLICT (user_id) DO UPDATE SET
                        weekly_floor = CASE WHEN tower_progress.week_key <> $2 THEN 0 ELSE tower_progress.weekly_floor END,
                        week_key = $2
                    RETURNING *
                    """,
                    user_id,
                    wk,
                )
                already_claimed = await conn.fetchval(
                    "SELECT 1 FROM tower_floor_claims WHERE user_id = $1 AND floor = $2",
                    user_id,
                    floor,
                )
                first_time = already_claimed is None
                if first_time:
                    await conn.execute(
                        "INSERT INTO tower_floor_claims (user_id, floor) VALUES ($1, $2)",
                        user_id,
                        floor,
                    )
                    await conn.execute(
                        """
                        UPDATE users
                        SET coins = coins + $2,
                            gems = gems + $3,
                            free_spins_bonus = free_spins_bonus + $4,
                            last_active_at = NOW()
                        WHERE id = $1
                        """,
                        user_id,
                        reward_coins,
                        reward_gems,
                        reward_spins,
                    )

                new_highest = max(int(prog["highest_floor"]), floor)
                new_current = max(int(prog["current_floor"]), floor + 1)
                new_weekly = max(int(prog["weekly_floor"]) if prog["week_key"] == wk else 0, floor)
                await conn.execute(
                    """
                    UPDATE tower_progress
                    SET highest_floor = $2,
                        current_floor = $3,
                        weekly_floor = $4,
                        week_key = $5,
                        total_clears = total_clears + 1,
                        updated_at = NOW()
                    WHERE user_id = $1
                    """,
                    user_id,
                    new_highest,
                    new_current,
                    new_weekly,
                    wk,
                )

                bonus_card: Optional[Dict[str, Any]] = None
                if first_time and floor % 10 == 0:
                    rarities = ["legendary", "mythic"] if floor % 20 == 0 else ["epic", "legendary"]
                    card = await conn.fetchrow(
                        """
                        SELECT * FROM cards
                        WHERE is_active = TRUE AND rarity = ANY($1::text[])
                        ORDER BY RANDOM()
                        LIMIT 1
                        """,
                        rarities,
                    )
                    if card is None:
                        card = await conn.fetchrow("SELECT * FROM cards WHERE is_active = TRUE ORDER BY RANDOM() LIMIT 1")
                    if card is not None:
                        granted, _ = await self.base.grant_card_to_user(user_id, card["id"], stars=1, quantity=1, conn=conn)
                        bonus_card = dict(granted)
                        await conn.execute(
                            """
                            INSERT INTO chest_logs (user_id, chest_type, card_id, rarity, was_pity)
                            VALUES ($1, 'tower', $2, $3, FALSE)
                            """,
                            user_id,
                            card["id"],
                            card["rarity"],
                        )
                return first_time, bonus_card

    async def get_tower_weekly_leaderboard(self, limit: int = 10, week_key: Optional[str] = None) -> List[Dict[str, Any]]:
        wk = week_key or current_week_key()
        rows = await self.pool.fetch(
            """
            SELECT u.id, u.first_name, u.username, u.language, tp.weekly_floor AS floor, tp.highest_floor
            FROM tower_progress tp
            JOIN users u ON u.id = tp.user_id
            WHERE tp.week_key = $1 AND tp.weekly_floor > 0 AND u.is_banned = FALSE
            ORDER BY tp.weekly_floor DESC, tp.updated_at ASC
            LIMIT $2
            """,
            wk,
            limit,
        )
        return [dict(r) for r in rows]

    async def payout_tower_weekly(self, week_key: Optional[str] = None) -> List[Dict[str, Any]]:
        """Pays TOP-10 weekly Tower players bonus Gems once per ISO week."""
        wk = week_key or current_week_key()
        last_paid = str(await self.base.get_setting("tower_last_payout_week", "") or "")
        if last_paid == wk:
            return []
        top = await self.get_tower_weekly_leaderboard(limit=10, week_key=wk)
        if not top:
            return []
        payouts: List[Dict[str, Any]] = []
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                for idx, entry in enumerate(top):
                    gems = TOWER_WEEKLY_REWARDS[idx] if idx < len(TOWER_WEEKLY_REWARDS) else 5
                    await conn.execute("UPDATE users SET gems = gems + $2 WHERE id = $1", entry["id"], gems)
                    payouts.append({**entry, "rank": idx + 1, "gems": gems})
        await self.base.set_setting("tower_last_payout_week", wk)
        return payouts

    # ------------------------------------------------------------------
    # 2. EXPEDITIONS (AFK)
    # ------------------------------------------------------------------

    async def get_max_expedition_slots(self, user: asyncpg.Record) -> int:
        base_slots = 2
        vip_bonus = 1 if await self.base.is_user_vip(user) else 0
        extra = int(user["extra_exp_slots"] or 0)
        return base_slots + vip_bonus + extra

    async def get_user_expeditions(self, user_id: int) -> List[Dict[str, Any]]:
        rows = await self.pool.fetch(
            """
            SELECT e.*, c.name, c.anime_title, c.element
            FROM expeditions e
            JOIN cards c ON c.id = e.card_id
            WHERE e.user_id = $1 AND e.status = 'active'
            ORDER BY e.ends_at ASC
            """,
            user_id,
        )
        return [dict(r) for r in rows]

    async def get_available_expedition_cards(self, user_id: int, limit: int = 12) -> List[Dict[str, Any]]:
        """Lists owned cards NOT currently locked in deck or active expeditions (unless extra copies exist)."""
        rows = await self.pool.fetch(
            """
            SELECT uc.*, c.name, c.anime_title, c.rarity, c.element
            FROM user_cards uc
            JOIN cards c ON c.id = uc.card_id
            WHERE uc.user_id = $1
              AND uc.quantity > 0
              AND NOT EXISTS (
                  SELECT 1 FROM user_decks ud WHERE ud.user_id = $1 AND ud.user_card_id = uc.id
              )
              AND (
                  SELECT COUNT(*) FROM expeditions e
                  WHERE e.user_id = $1 AND e.user_card_id = uc.id AND e.status = 'active'
              ) < uc.quantity
            ORDER BY uc.power DESC, uc.stars DESC
            LIMIT $2
            """,
            user_id,
            limit,
        )
        return [dict(r) for r in rows]

    async def start_expedition(
        self,
        user_id: int,
        user_card_id: int,
        duration_hours: int,
        reward_coins: int,
        reward_gems: int,
        reward_shards: int,
        max_slots: int,
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                active_count = int(
                    await conn.fetchval(
                        "SELECT COUNT(*) FROM expeditions WHERE user_id = $1 AND status = 'active'",
                        user_id,
                    )
                )
                if active_count >= max_slots:
                    return "no_slots", None

                uc = await conn.fetchrow(
                    """
                    SELECT uc.*, c.rarity, c.name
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

                in_deck = await conn.fetchval(
                    "SELECT 1 FROM user_decks WHERE user_id = $1 AND user_card_id = $2",
                    user_id,
                    user_card_id,
                )
                if in_deck:
                    return "in_deck", None

                busy = int(
                    await conn.fetchval(
                        "SELECT COUNT(*) FROM expeditions WHERE user_id = $1 AND user_card_id = $2 AND status = 'active'",
                        user_id,
                        user_card_id,
                    )
                )
                if busy >= int(uc["quantity"]):
                    return "card_busy", None

                ends_at = datetime.now(timezone.utc) + timedelta(hours=duration_hours)
                row = await conn.fetchrow(
                    """
                    INSERT INTO expeditions (
                        user_id, user_card_id, card_id, rarity, stars, duration_hours,
                        reward_coins, reward_gems, reward_shards, ends_at
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                    RETURNING *
                    """,
                    user_id,
                    user_card_id,
                    uc["card_id"],
                    uc["rarity"],
                    uc["stars"],
                    duration_hours,
                    reward_coins,
                    reward_gems,
                    reward_shards,
                    ends_at,
                )
                out = dict(row)
                out["name"] = uc["name"]
                return "ok", out

    async def claim_expedition(self, user_id: int, exp_id: int) -> Tuple[str, Optional[Dict[str, Any]]]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                exp = await conn.fetchrow(
                    "SELECT * FROM expeditions WHERE id = $1 AND user_id = $2 FOR UPDATE",
                    exp_id,
                    user_id,
                )
                if exp is None or exp["status"] != "active":
                    return "not_found", None
                ends_at = exp["ends_at"]
                if ends_at.tzinfo is None:
                    ends_at = ends_at.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) < ends_at:
                    rem = int((ends_at - datetime.now(timezone.utc)).total_seconds())
                    return "not_ready", {"remaining": max(1, rem)}

                await conn.execute(
                    "UPDATE expeditions SET status = 'claimed', claimed_at = NOW() WHERE id = $1",
                    exp_id,
                )
                await conn.execute(
                    """
                    UPDATE users
                    SET coins = coins + $2,
                        gems = gems + $3,
                        shards = shards + $4,
                        expeditions_done = expeditions_done + 1
                    WHERE id = $1
                    """,
                    user_id,
                    exp["reward_coins"],
                    exp["reward_gems"],
                    exp["reward_shards"],
                )
                return "ok", dict(exp)

    async def unlock_extra_expedition_slot(self, user_id: int, gem_cost: int) -> str:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                user = await conn.fetchrow("SELECT gems, extra_exp_slots FROM users WHERE id = $1 FOR UPDATE", user_id)
                if user is None:
                    return "not_found"
                if int(user["extra_exp_slots"]) >= 3:
                    return "max_slots"
                if int(user["gems"]) < gem_cost:
                    return "insufficient_gems"
                await conn.execute(
                    "UPDATE users SET gems = gems - $2, extra_exp_slots = extra_exp_slots + 1 WHERE id = $1",
                    user_id,
                    gem_cost,
                )
                return "ok"

    # ------------------------------------------------------------------
    # 3. BATTLE PASS (30-DAY SEASONAL)
    # ------------------------------------------------------------------

    async def get_active_season(self) -> Dict[str, Any]:
        row = await self.pool.fetchrow(
            "SELECT * FROM battle_pass_seasons WHERE is_active = TRUE ORDER BY season_id DESC LIMIT 1"
        )
        now = datetime.now(timezone.utc)
        if row is not None:
            ends_at = row["ends_at"]
            if ends_at.tzinfo is None:
                ends_at = ends_at.replace(tzinfo=timezone.utc)
            if ends_at > now:
                return dict(row)
            # Rotate to next 30-day season automatically
            next_id = int(row["season_id"]) + 1
            await self.pool.execute("UPDATE battle_pass_seasons SET is_active = FALSE WHERE season_id = $1", row["season_id"])
        else:
            max_id = await self.pool.fetchval("SELECT COALESCE(MAX(season_id), 0) FROM battle_pass_seasons")
            next_id = int(max_id) + 1

        mythic_id = await self.pool.fetchval(
            "SELECT id FROM cards WHERE is_active = TRUE AND rarity = 'mythic' ORDER BY RANDOM() LIMIT 1"
        )
        created = await self.pool.fetchrow(
            """
            INSERT INTO battle_pass_seasons (season_id, title, starts_at, ends_at, mythic_card_id, frame_code, is_active)
            VALUES ($1, $2, NOW(), NOW() + INTERVAL '30 days', $3, 'season_s1', TRUE)
            ON CONFLICT (season_id) DO UPDATE SET is_active = TRUE
            RETURNING *
            """,
            next_id,
            f"Season {next_id}: Rising Legends",
            mythic_id,
        )
        return dict(created)

    async def get_bp_progress(self, user_id: int) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        season = await self.get_active_season()
        row = await self.pool.fetchrow(
            """
            INSERT INTO battle_pass_progress (user_id, season_id, xp, level)
            VALUES ($1, $2, 0, 1)
            ON CONFLICT (user_id, season_id) DO NOTHING
            RETURNING *
            """,
            user_id,
            season["season_id"],
        )
        if row is None:
            row = await self.pool.fetchrow(
                "SELECT * FROM battle_pass_progress WHERE user_id = $1 AND season_id = $2",
                user_id,
                season["season_id"],
            )
        prog = dict(row)
        prog["claimed_free_levels"] = _decode_json_list(prog.get("claimed_free_levels"))
        prog["claimed_prem_levels"] = _decode_json_list(prog.get("claimed_prem_levels"))
        return season, prog

    async def add_bp_xp(self, user_id: int, xp_gain: int) -> Tuple[int, int]:
        """Adds BP XP and returns (new_level, new_xp)."""
        if xp_gain <= 0:
            return 1, 0
        season = await self.get_active_season()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO battle_pass_progress (user_id, season_id, xp, level)
                    VALUES ($1, $2, 0, 1)
                    ON CONFLICT (user_id, season_id) DO NOTHING
                    """,
                    user_id,
                    season["season_id"],
                )
                row = await conn.fetchrow(
                    "SELECT xp, level FROM battle_pass_progress WHERE user_id = $1 AND season_id = $2 FOR UPDATE",
                    user_id,
                    season["season_id"],
                )
                new_xp = int(row["xp"]) + xp_gain
                new_level = min(BP_MAX_LEVEL, 1 + (new_xp // BP_XP_PER_LEVEL))
                await conn.execute(
                    """
                    UPDATE battle_pass_progress
                    SET xp = $3, level = $4, updated_at = NOW()
                    WHERE user_id = $1 AND season_id = $2
                    """,
                    user_id,
                    season["season_id"],
                    new_xp,
                    new_level,
                )
                return new_level, new_xp

    async def unlock_bp_premium(self, user_id: int) -> Dict[str, Any]:
        season = await self.get_active_season()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO battle_pass_progress (user_id, season_id, is_premium)
                    VALUES ($1, $2, TRUE)
                    ON CONFLICT (user_id, season_id) DO UPDATE SET is_premium = TRUE, updated_at = NOW()
                    """,
                    user_id,
                    season["season_id"],
                )
        # Unlock seasonal profile frame immediately
        await self.unlock_frame(user_id, season["frame_code"])
        return season

    async def claim_bp_reward(
        self,
        user_id: int,
        track: str,
        level: int,
        reward: Dict[str, Any],
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """track: 'free' or 'prem'."""
        season = await self.get_active_season()
        col = "claimed_free_levels" if track == "free" else "claimed_prem_levels"
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    "SELECT * FROM battle_pass_progress WHERE user_id = $1 AND season_id = $2 FOR UPDATE",
                    user_id,
                    season["season_id"],
                )
                if row is None:
                    return "not_found", None
                if int(row["level"]) < level:
                    return "locked", None
                if track == "prem" and not bool(row["is_premium"]):
                    return "need_premium", None
                claimed = [int(x) for x in _decode_json_list(row[col])]
                if level in claimed:
                    return "already_claimed", None
                claimed.append(level)
                await conn.execute(
                    f"UPDATE battle_pass_progress SET {col} = $3::jsonb, updated_at = NOW() WHERE user_id = $1 AND season_id = $2",
                    user_id,
                    season["season_id"],
                    json.dumps(sorted(claimed)),
                )

                coins = int(reward.get("coins", 0))
                gems = int(reward.get("gems", 0))
                spins = int(reward.get("spins", 0))
                await conn.execute(
                    """
                    UPDATE users
                    SET coins = coins + $2, gems = gems + $3, free_spins_bonus = free_spins_bonus + $4
                    WHERE id = $1
                    """,
                    user_id,
                    coins,
                    gems,
                    spins,
                )

                card_out: Optional[Dict[str, Any]] = None
                if reward.get("card_rarity"):
                    rarity_pick = reward["card_rarity"]
                    card = None
                    if rarity_pick == "mythic" and season.get("mythic_card_id"):
                        card = await conn.fetchrow("SELECT * FROM cards WHERE id = $1", season["mythic_card_id"])
                    if card is None:
                        card = await conn.fetchrow(
                            "SELECT * FROM cards WHERE is_active = TRUE AND rarity = $1 ORDER BY RANDOM() LIMIT 1",
                            rarity_pick,
                        )
                    if card is None:
                        card = await conn.fetchrow("SELECT * FROM cards WHERE is_active = TRUE ORDER BY RANDOM() LIMIT 1")
                    if card is not None:
                        granted, _ = await self.base.grant_card_to_user(user_id, card["id"], stars=1, quantity=1, conn=conn)
                        card_out = dict(granted)

                if reward.get("frame"):
                    user_frames_raw = await conn.fetchval("SELECT unlocked_frames FROM users WHERE id = $1", user_id)
                    frames = _decode_json_list(user_frames_raw)
                    if reward["frame"] not in frames:
                        frames.append(reward["frame"])
                        await conn.execute(
                            "UPDATE users SET unlocked_frames = $2::jsonb WHERE id = $1",
                            user_id,
                            json.dumps(frames),
                        )

                return "ok", {"reward": reward, "card": card_out}

    # ------------------------------------------------------------------
    # 4A. P2P DIRECT TRADE (Anti-Scam: any edit resets BOTH confirms)
    # ------------------------------------------------------------------

    async def create_trade(self, initiator_id: int, partner_id: int) -> Tuple[str, Optional[int]]:
        if initiator_id == partner_id:
            return "self_trade", None
        partner = await self.base.get_user(partner_id)
        if partner is None:
            return "partner_not_found", None
        tid = await self.pool.fetchval(
            """
            INSERT INTO trades (initiator_id, partner_id)
            VALUES ($1, $2)
            RETURNING id
            """,
            initiator_id,
            partner_id,
        )
        return "ok", int(tid)

    async def get_trade(self, trade_id: int) -> Optional[Dict[str, Any]]:
        row = await self.pool.fetchrow(
            """
            SELECT t.*,
                   u1.first_name AS init_name, u1.username AS init_username, u1.language AS init_lang,
                   u2.first_name AS part_name, u2.username AS part_username, u2.language AS part_lang,
                   c1.name AS init_card_name, c1.rarity AS init_card_rarity,
                   c2.name AS part_card_name, c2.rarity AS part_card_rarity
            FROM trades t
            JOIN users u1 ON u1.id = t.initiator_id
            JOIN users u2 ON u2.id = t.partner_id
            LEFT JOIN cards c1 ON c1.id = t.init_card_id
            LEFT JOIN cards c2 ON c2.id = t.part_card_id
            WHERE t.id = $1
            """,
            trade_id,
        )
        return dict(row) if row else None

    async def list_user_trades(self, user_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        rows = await self.pool.fetch(
            """
            SELECT t.*,
                   u1.first_name AS init_name,
                   u2.first_name AS part_name
            FROM trades t
            JOIN users u1 ON u1.id = t.initiator_id
            JOIN users u2 ON u2.id = t.partner_id
            WHERE (t.initiator_id = $1 OR t.partner_id = $1) AND t.status = 'pending'
            ORDER BY t.updated_at DESC
            LIMIT $2
            """,
            user_id,
            limit,
        )
        return [dict(r) for r in rows]

    async def update_trade_offer(
        self,
        trade_id: int,
        actor_id: int,
        *,
        user_card_id: Optional[int] = None,
        clear_card: bool = False,
        coins: Optional[int] = None,
        gems: Optional[int] = None,
    ) -> str:
        """Updates one side's offer and ALWAYS resets both confirmations (anti-scam)."""
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                t = await conn.fetchrow("SELECT * FROM trades WHERE id = $1 FOR UPDATE", trade_id)
                if t is None or t["status"] != "pending":
                    return "not_available"
                if actor_id == t["initiator_id"]:
                    prefix = "init"
                elif actor_id == t["partner_id"]:
                    prefix = "part"
                else:
                    return "forbidden"

                uc_id_val = t[f"{prefix}_user_card_id"]
                card_id_val = t[f"{prefix}_card_id"]
                stars_val = t[f"{prefix}_stars"]
                coins_val = int(t[f"{prefix}_coins"])
                gems_val = int(t[f"{prefix}_gems"])

                if clear_card:
                    uc_id_val = None
                    card_id_val = None
                    stars_val = None
                elif user_card_id is not None:
                    uc = await conn.fetchrow(
                        "SELECT * FROM user_cards WHERE id = $1 AND user_id = $2 AND quantity > 0",
                        user_card_id,
                        actor_id,
                    )
                    if uc is None:
                        return "card_not_found"
                    in_deck = await conn.fetchval(
                        "SELECT 1 FROM user_decks WHERE user_id = $1 AND user_card_id = $2",
                        actor_id,
                        user_card_id,
                    )
                    if in_deck and int(uc["quantity"]) <= 1:
                        return "in_deck"
                    uc_id_val = uc["id"]
                    card_id_val = uc["card_id"]
                    stars_val = uc["stars"]

                if coins is not None:
                    if coins < 0:
                        return "invalid_amount"
                    coins_val = coins
                if gems is not None:
                    if gems < 0:
                        return "invalid_amount"
                    gems_val = gems

                await conn.execute(
                    f"""
                    UPDATE trades
                    SET {prefix}_user_card_id = $2,
                        {prefix}_card_id = $3,
                        {prefix}_stars = $4,
                        {prefix}_coins = $5,
                        {prefix}_gems = $6,
                        init_confirmed = FALSE,
                        part_confirmed = FALSE,
                        revision = revision + 1,
                        updated_at = NOW()
                    WHERE id = $1
                    """,
                    trade_id,
                    uc_id_val,
                    card_id_val,
                    stars_val,
                    coins_val,
                    gems_val,
                )
                return "ok"

    async def confirm_trade(self, trade_id: int, actor_id: int) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Marks actor confirmed. If both confirmed, executes atomic FOR UPDATE swap!"""
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                t = await conn.fetchrow("SELECT * FROM trades WHERE id = $1 FOR UPDATE", trade_id)
                if t is None or t["status"] != "pending":
                    return "not_available", None
                if actor_id == t["initiator_id"]:
                    init_c, part_c = True, bool(t["part_confirmed"])
                elif actor_id == t["partner_id"]:
                    init_c, part_c = bool(t["init_confirmed"]), True
                else:
                    return "forbidden", None

                if not (init_c and part_c):
                    await conn.execute(
                        "UPDATE trades SET init_confirmed = $2, part_confirmed = $3, updated_at = NOW() WHERE id = $1",
                        trade_id,
                        init_c,
                        part_c,
                    )
                    return "waiting", None

                # Both confirmed: lock both users in consistent ID order to prevent deadlocks
                uid_a, uid_b = sorted([int(t["initiator_id"]), int(t["partner_id"])])
                await conn.fetch("SELECT id FROM users WHERE id IN ($1, $2) ORDER BY id FOR UPDATE", uid_a, uid_b)
                u1 = await conn.fetchrow("SELECT * FROM users WHERE id = $1", t["initiator_id"])
                u2 = await conn.fetchrow("SELECT * FROM users WHERE id = $1", t["partner_id"])
                if u1["coins"] < t["init_coins"] or u1["gems"] < t["init_gems"]:
                    return "init_insufficient", None
                if u2["coins"] < t["part_coins"] or u2["gems"] < t["part_gems"]:
                    return "part_insufficient", None

                # Validate and lock offered cards
                uc1 = None
                uc2 = None
                if t["init_user_card_id"]:
                    uc1 = await conn.fetchrow(
                        "SELECT * FROM user_cards WHERE id = $1 AND user_id = $2 FOR UPDATE",
                        t["init_user_card_id"],
                        t["initiator_id"],
                    )
                    if uc1 is None or uc1["quantity"] <= 0:
                        return "card_missing", None
                if t["part_user_card_id"]:
                    uc2 = await conn.fetchrow(
                        "SELECT * FROM user_cards WHERE id = $1 AND user_id = $2 FOR UPDATE",
                        t["part_user_card_id"],
                        t["partner_id"],
                    )
                    if uc2 is None or uc2["quantity"] <= 0:
                        return "card_missing", None

                # Execute currency transfers
                await conn.execute(
                    "UPDATE users SET coins = coins - $2 + $3, gems = gems - $4 + $5 WHERE id = $1",
                    t["initiator_id"],
                    t["init_coins"],
                    t["part_coins"],
                    t["init_gems"],
                    t["part_gems"],
                )
                await conn.execute(
                    "UPDATE users SET coins = coins - $2 + $3, gems = gems - $4 + $5 WHERE id = $1",
                    t["partner_id"],
                    t["part_coins"],
                    t["init_coins"],
                    t["part_gems"],
                    t["init_gems"],
                )

                # Execute card swaps
                if uc1 is not None:
                    await conn.execute("UPDATE user_cards SET quantity = quantity - 1, updated_at = NOW() WHERE id = $1", uc1["id"])
                    await self.base.grant_card_to_user(t["partner_id"], uc1["card_id"], stars=int(uc1["stars"]), quantity=1, conn=conn)
                if uc2 is not None:
                    await conn.execute("UPDATE user_cards SET quantity = quantity - 1, updated_at = NOW() WHERE id = $1", uc2["id"])
                    await self.base.grant_card_to_user(t["initiator_id"], uc2["card_id"], stars=int(uc2["stars"]), quantity=1, conn=conn)

                await conn.execute(
                    "UPDATE trades SET status = 'completed', init_confirmed = TRUE, part_confirmed = TRUE, updated_at = NOW() WHERE id = $1",
                    trade_id,
                )
                return "completed", dict(t)

    async def cancel_trade(self, trade_id: int, actor_id: int) -> str:
        res = await self.pool.execute(
            """
            UPDATE trades
            SET status = 'cancelled', updated_at = NOW()
            WHERE id = $1 AND status = 'pending' AND (initiator_id = $2 OR partner_id = $2)
            """,
            trade_id,
            actor_id,
        )
        return "ok" if res.endswith("1") else "not_available"

    # ------------------------------------------------------------------
    # 4B. AUCTION HOUSE (24h, Mythic & 4-5 star cards)
    # ------------------------------------------------------------------

    async def create_auction(
        self,
        seller_id: int,
        user_card_id: int,
        currency: str,
        start_price: int,
        min_increment: int,
        duration_hours: int = 24,
    ) -> Tuple[str, Optional[int]]:
        if currency not in ("coins", "gems") or start_price <= 0 or min_increment <= 0:
            return "invalid_price", None
        comm = float(await self.base.get_setting("marketplace_commission_pct", 5.0))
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
                    seller_id,
                )
                if uc is None or uc["quantity"] <= 0:
                    return "not_found", None
                # Only Mythic OR 4-5 star cards allowed
                if uc["rarity"] != "mythic" and int(uc["stars"]) < 4:
                    return "not_eligible", None
                in_deck = await conn.fetchval(
                    "SELECT 1 FROM user_decks WHERE user_id = $1 AND user_card_id = $2",
                    seller_id,
                    user_card_id,
                )
                if in_deck and int(uc["quantity"]) <= 1:
                    return "in_deck", None

                await conn.execute("UPDATE user_cards SET quantity = quantity - 1, updated_at = NOW() WHERE id = $1", uc["id"])
                ends_at = datetime.now(timezone.utc) + timedelta(hours=duration_hours)
                aid = await conn.fetchval(
                    """
                    INSERT INTO auctions (
                        seller_id, card_id, stars, currency, start_price, min_increment, commission_pct, ends_at
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                    RETURNING id
                    """,
                    seller_id,
                    uc["card_id"],
                    uc["stars"],
                    currency,
                    start_price,
                    min_increment,
                    comm,
                    ends_at,
                )
                return "ok", int(aid)

    async def list_active_auctions(self, page: int = 1, per_page: int = 5) -> Tuple[List[Dict[str, Any]], int]:
        total = int(await self.pool.fetchval("SELECT COUNT(*) FROM auctions WHERE status = 'active' AND ends_at > NOW()"))
        offset = max(0, (page - 1) * per_page)
        rows = await self.pool.fetch(
            """
            SELECT a.*, c.name, c.anime_title, c.rarity, c.element,
                   u.first_name AS seller_name, l.first_name AS leader_name
            FROM auctions a
            JOIN cards c ON c.id = a.card_id
            JOIN users u ON u.id = a.seller_id
            LEFT JOIN users l ON l.id = a.leader_id
            WHERE a.status = 'active' AND a.ends_at > NOW()
            ORDER BY a.ends_at ASC
            LIMIT $1 OFFSET $2
            """,
            per_page,
            offset,
        )
        return [dict(r) for r in rows], total

    async def get_auction(self, auction_id: int) -> Optional[Dict[str, Any]]:
        row = await self.pool.fetchrow(
            """
            SELECT a.*, c.name, c.anime_title, c.rarity, c.element, c.char_class,
                   u.first_name AS seller_name, l.first_name AS leader_name
            FROM auctions a
            JOIN cards c ON c.id = a.card_id
            JOIN users u ON u.id = a.seller_id
            LEFT JOIN users l ON l.id = a.leader_id
            WHERE a.id = $1
            """,
            auction_id,
        )
        return dict(row) if row else None

    async def place_bid(self, bidder_id: int, auction_id: int, bid_amount: int) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Places a bid atomically and immediately refunds the previous leader."""
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                auc = await conn.fetchrow("SELECT * FROM auctions WHERE id = $1 FOR UPDATE", auction_id)
                if auc is None or auc["status"] != "active":
                    return "not_available", None
                ends_at = auc["ends_at"]
                if ends_at.tzinfo is None:
                    ends_at = ends_at.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) >= ends_at:
                    return "ended", None
                if auc["seller_id"] == bidder_id:
                    return "own_auction", None

                min_needed = int(auc["start_price"]) if int(auc["current_bid"]) == 0 else int(auc["current_bid"]) + int(auc["min_increment"])
                if bid_amount < min_needed:
                    return "too_low", {"min_needed": min_needed}

                currency = auc["currency"]
                prev_leader_id = auc["leader_id"]
                prev_bid = int(auc["current_bid"])

                # If same leader raises bid, charge only the difference
                if prev_leader_id == bidder_id:
                    charge = bid_amount - prev_bid
                else:
                    charge = bid_amount

                bidder = await conn.fetchrow("SELECT * FROM users WHERE id = $1 FOR UPDATE", bidder_id)
                if bidder is None or int(bidder[currency]) < charge:
                    return "insufficient_funds", None

                await conn.execute(
                    f"UPDATE users SET {currency} = {currency} - $2 WHERE id = $1",
                    bidder_id,
                    charge,
                )
                # Immediately refund previous leader
                if prev_leader_id is not None and prev_leader_id != bidder_id and prev_bid > 0:
                    await conn.execute(
                        f"UPDATE users SET {currency} = {currency} + $2 WHERE id = $1",
                        prev_leader_id,
                        prev_bid,
                    )

                await conn.execute(
                    "INSERT INTO auction_bids (auction_id, bidder_id, amount) VALUES ($1, $2, $3)",
                    auction_id,
                    bidder_id,
                    bid_amount,
                )
                await conn.execute(
                    "UPDATE auctions SET current_bid = $2, leader_id = $3 WHERE id = $1",
                    auction_id,
                    bid_amount,
                    bidder_id,
                )
                return "ok", {
                    "auction_id": auction_id,
                    "amount": bid_amount,
                    "currency": currency,
                    "prev_leader_id": prev_leader_id if prev_leader_id != bidder_id else None,
                    "prev_bid": prev_bid,
                }

    async def settle_expired_auctions(self) -> List[Dict[str, Any]]:
        """Settles all active auctions past ends_at atomically."""
        settled: List[Dict[str, Any]] = []
        expired_ids = [
            r["id"]
            for r in await self.pool.fetch(
                "SELECT id FROM auctions WHERE status = 'active' AND ends_at <= NOW() ORDER BY ends_at ASC LIMIT 50"
            )
        ]
        for aid in expired_ids:
            async with self.pool.acquire() as conn:
                async with conn.transaction():
                    auc = await conn.fetchrow("SELECT * FROM auctions WHERE id = $1 AND status = 'active' FOR UPDATE", aid)
                    if auc is None:
                        continue
                    card_row = await conn.fetchrow("SELECT name FROM cards WHERE id = $1", auc["card_id"])
                    card_name = card_row["name"] if card_row else "Card"
                    if auc["leader_id"] is not None and int(auc["current_bid"]) > 0:
                        price = int(auc["current_bid"])
                        comm = int(math.floor(price * float(auc["commission_pct"]) / 100.0))
                        payout = max(0, price - comm)
                        currency = auc["currency"]
                        await conn.execute(
                            f"UPDATE users SET {currency} = {currency} + $2 WHERE id = $1",
                            auc["seller_id"],
                            payout,
                        )
                        await self.base.grant_card_to_user(
                            auc["leader_id"],
                            auc["card_id"],
                            stars=int(auc["stars"]),
                            quantity=1,
                            conn=conn,
                        )
                        settled.append({
                            "auction_id": aid,
                            "seller_id": auc["seller_id"],
                            "winner_id": auc["leader_id"],
                            "price": price,
                            "payout": payout,
                            "currency": currency,
                            "card_name": card_name,
                            "stars": auc["stars"],
                        })
                    else:
                        # No bids -> return card to seller
                        await self.base.grant_card_to_user(
                            auc["seller_id"],
                            auc["card_id"],
                            stars=int(auc["stars"]),
                            quantity=1,
                            conn=conn,
                        )
                        settled.append({
                            "auction_id": aid,
                            "seller_id": auc["seller_id"],
                            "winner_id": None,
                            "price": 0,
                            "payout": 0,
                            "currency": auc["currency"],
                            "card_name": card_name,
                            "stars": auc["stars"],
                        })
                    await conn.execute(
                        "UPDATE auctions SET status = 'settled', settled_at = NOW() WHERE id = $1",
                        aid,
                    )
        return settled

    # ------------------------------------------------------------------
    # 6. ACHIEVEMENTS, TITLES & FRAMES
    # ------------------------------------------------------------------

    async def get_achievement_metrics(self, user_id: int) -> Dict[str, int]:
        user = await self.base.get_user(user_id)
        tower = await self.get_tower_progress(user_id)
        has_5star = int(
            await self.pool.fetchval(
                "SELECT COUNT(*) FROM user_cards WHERE user_id = $1 AND stars >= 5 AND quantity > 0",
                user_id,
            )
        )
        return {
            "chests_opened": int(user["chests_opened"]) if user else 0,
            "has_5star": has_5star,
            "tower_floor": int(tower["highest_floor"]),
            "market_sales": int(user["market_sales_count"]) if user else 0,
            "wins_pvp": int(user["wins_pvp"]) if user else 0,
            "expeditions_done": int(user["expeditions_done"]) if user else 0,
        }

    async def get_user_achievements(self, user_id: int) -> Dict[str, Dict[str, Any]]:
        rows = await self.pool.fetch("SELECT * FROM user_achievements WHERE user_id = $1", user_id)
        return {r["achievement_code"]: dict(r) for r in rows}

    async def claim_achievement(
        self,
        user_id: int,
        code: str,
        reward_gems: int,
        unlock_frame_code: Optional[str] = None,
    ) -> str:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                existing = await conn.fetchrow(
                    "SELECT * FROM user_achievements WHERE user_id = $1 AND achievement_code = $2 FOR UPDATE",
                    user_id,
                    code,
                )
                if existing and existing["claimed"]:
                    return "already_claimed"
                await conn.execute(
                    """
                    INSERT INTO user_achievements (user_id, achievement_code, claimed)
                    VALUES ($1, $2, TRUE)
                    ON CONFLICT (user_id, achievement_code) DO UPDATE SET claimed = TRUE
                    """,
                    user_id,
                    code,
                )
                await conn.execute("UPDATE users SET gems = gems + $2 WHERE id = $1", user_id, reward_gems)
                if unlock_frame_code:
                    raw = await conn.fetchval("SELECT unlocked_frames FROM users WHERE id = $1", user_id)
                    frames = _decode_json_list(raw)
                    if unlock_frame_code not in frames:
                        frames.append(unlock_frame_code)
                        await conn.execute(
                            "UPDATE users SET unlocked_frames = $2::jsonb WHERE id = $1",
                            user_id,
                            json.dumps(frames),
                        )
                return "ok"

    async def set_active_title(self, user_id: int, title_code: Optional[str]) -> None:
        await self.pool.execute("UPDATE users SET active_title = $2 WHERE id = $1", user_id, title_code)

    async def unlock_frame(self, user_id: int, frame_code: str) -> None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                raw = await conn.fetchval("SELECT unlocked_frames FROM users WHERE id = $1 FOR UPDATE", user_id)
                frames = _decode_json_list(raw)
                if frame_code not in frames:
                    frames.append(frame_code)
                    await conn.execute(
                        "UPDATE users SET unlocked_frames = $2::jsonb WHERE id = $1",
                        user_id,
                        json.dumps(frames),
                    )

    async def set_active_frame(self, user_id: int, frame_code: str) -> bool:
        raw = await self.pool.fetchval("SELECT unlocked_frames FROM users WHERE id = $1", user_id)
        frames = _decode_json_list(raw)
        if frame_code not in frames:
            return False
        await self.pool.execute("UPDATE users SET active_frame = $2 WHERE id = $1", user_id, frame_code)
        return True

    # ------------------------------------------------------------------
    # 7. LIMITED BANNERS & PROMO CODES
    # ------------------------------------------------------------------

    async def get_active_banner(self) -> Optional[Dict[str, Any]]:
        row = await self.pool.fetchrow(
            """
            SELECT * FROM limited_banners
            WHERE is_active = TRUE AND ends_at > NOW()
            ORDER BY created_at DESC
            LIMIT 1
            """
        )
        return dict(row) if row else None

    async def create_banner(
        self,
        *,
        title: str,
        anime_title: str,
        rate_multiplier: float,
        duration_days: int,
        cost_gems: int,
        created_by: int,
    ) -> Dict[str, Any]:
        ends_at = datetime.now(timezone.utc) + timedelta(days=duration_days)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("UPDATE limited_banners SET is_active = FALSE WHERE is_active = TRUE")
                row = await conn.fetchrow(
                    """
                    INSERT INTO limited_banners (title, anime_title, rate_multiplier, cost_gems, ends_at, created_by)
                    VALUES ($1, $2, $3, $4, $5, $6)
                    RETURNING *
                    """,
                    title,
                    anime_title,
                    rate_multiplier,
                    cost_gems,
                    ends_at,
                    created_by,
                )
                return dict(row)

    async def deactivate_banners(self) -> None:
        await self.pool.execute("UPDATE limited_banners SET is_active = FALSE WHERE is_active = TRUE")

    async def get_random_card_by_anime_and_rarities(
        self,
        anime_title: str,
        rarities: List[str],
    ) -> Optional[asyncpg.Record]:
        row = await self.pool.fetchrow(
            """
            SELECT * FROM cards
            WHERE is_active = TRUE AND anime_title ILIKE $1 AND rarity = ANY($2::text[])
            ORDER BY RANDOM()
            LIMIT 1
            """,
            f"%{anime_title}%",
            rarities,
        )
        if row is not None:
            return row
        return await self.pool.fetchrow(
            "SELECT * FROM cards WHERE is_active = TRUE AND anime_title ILIKE $1 ORDER BY RANDOM() LIMIT 1",
            f"%{anime_title}%",
        )

    async def create_promo(
        self,
        *,
        code: str,
        reward_coins: int = 0,
        reward_gems: int = 0,
        reward_spins: int = 0,
        reward_card_id: Optional[int] = None,
        max_uses: int = 100,
        expires_days: int = 30,
        created_by: int,
    ) -> Dict[str, Any]:
        norm = code.strip().upper()
        expires_at = datetime.now(timezone.utc) + timedelta(days=expires_days) if expires_days > 0 else None
        row = await self.pool.fetchrow(
            """
            INSERT INTO promo_codes (
                code, reward_coins, reward_gems, reward_spins, reward_card_id, max_uses, expires_at, created_by
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (code) DO UPDATE SET
                reward_coins = EXCLUDED.reward_coins,
                reward_gems = EXCLUDED.reward_gems,
                reward_spins = EXCLUDED.reward_spins,
                reward_card_id = EXCLUDED.reward_card_id,
                max_uses = EXCLUDED.max_uses,
                expires_at = EXCLUDED.expires_at,
                is_active = TRUE
            RETURNING *
            """,
            norm,
            reward_coins,
            reward_gems,
            reward_spins,
            reward_card_id,
            max_uses,
            expires_at,
            created_by,
        )
        return dict(row)

    async def redeem_promo(self, user_id: int, raw_code: str) -> Tuple[str, Optional[Dict[str, Any]]]:
        code = raw_code.strip().upper()
        if not code:
            return "invalid", None
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                promo = await conn.fetchrow("SELECT * FROM promo_codes WHERE code = $1 FOR UPDATE", code)
                if promo is None or not bool(promo["is_active"]):
                    return "not_found", None
                if promo["expires_at"] is not None:
                    exp = promo["expires_at"]
                    if exp.tzinfo is None:
                        exp = exp.replace(tzinfo=timezone.utc)
                    if datetime.now(timezone.utc) > exp:
                        return "expired", None
                if int(promo["used_count"]) >= int(promo["max_uses"]):
                    return "exhausted", None
                used = await conn.fetchval(
                    "SELECT 1 FROM promo_redemptions WHERE code = $1 AND user_id = $2",
                    code,
                    user_id,
                )
                if used:
                    return "already_used", None

                await conn.execute("INSERT INTO promo_redemptions (code, user_id) VALUES ($1, $2)", code, user_id)
                await conn.execute("UPDATE promo_codes SET used_count = used_count + 1 WHERE code = $1", code)
                await conn.execute(
                    """
                    UPDATE users
                    SET coins = coins + $2, gems = gems + $3, free_spins_bonus = free_spins_bonus + $4
                    WHERE id = $1
                    """,
                    user_id,
                    promo["reward_coins"],
                    promo["reward_gems"],
                    promo["reward_spins"],
                )
                card_out: Optional[Dict[str, Any]] = None
                if promo["reward_card_id"]:
                    card = await conn.fetchrow("SELECT id FROM cards WHERE id = $1", promo["reward_card_id"])
                    if card:
                        granted, _ = await self.base.grant_card_to_user(user_id, card["id"], stars=1, quantity=1, conn=conn)
                        card_out = dict(granted)
                return "ok", {
                    "code": code,
                    "coins": int(promo["reward_coins"]),
                    "gems": int(promo["reward_gems"]),
                    "spins": int(promo["reward_spins"]),
                    "card": card_out,
                }

    # ------------------------------------------------------------------
    # ADMIN PHASE 2 STATS
    # ------------------------------------------------------------------

    async def get_phase2_admin_stats(self) -> Dict[str, Any]:
        row = await self.pool.fetchrow(
            """
            SELECT
                (SELECT COALESCE(MAX(highest_floor), 0) FROM tower_progress) AS tower_max_floor,
                (SELECT COUNT(*) FROM expeditions WHERE status = 'active') AS exp_active,
                (SELECT COUNT(*) FROM expeditions WHERE status = 'claimed') AS exp_claimed,
                (SELECT COUNT(*) FROM battle_pass_progress WHERE is_premium = TRUE) AS bp_premium_users,
                (SELECT COUNT(*) FROM trades WHERE status = 'completed') AS trades_done,
                (SELECT COUNT(*) FROM auctions WHERE status = 'active' AND ends_at > NOW()) AS auctions_active,
                (SELECT COUNT(*) FROM auctions WHERE status = 'settled') AS auctions_settled,
                (SELECT COUNT(*) FROM user_achievements WHERE claimed = TRUE) AS ach_claimed,
                (SELECT COUNT(*) FROM promo_redemptions) AS promo_uses
            """
        )
        return dict(row) if row else {}
