from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import asyncpg

from config import RARITY_ORDER
from database.repositories import Repository


def roll_rarity(drop_rates: Dict[str, float], allowed_rarities: Optional[List[str]] = None) -> str:
    pool = allowed_rarities or RARITY_ORDER
    weights = [max(0.0, float(drop_rates.get(r, 0.0))) for r in pool]
    if sum(weights) <= 0:
        weights = [1.0 for _ in pool]
    return random.choices(pool, weights=weights, k=1)[0]


class GachaService:
    """Handles chest opening probabilities, VIP cooldowns, and pity guarantee."""

    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    async def get_free_spin_remaining_seconds(self, user: asyncpg.Record) -> int:
        if user["free_spins_bonus"] > 0:
            return 0
        last_spin: Optional[datetime] = user["last_free_spin_at"]
        if last_spin is None:
            return 0
        if last_spin.tzinfo is None:
            last_spin = last_spin.replace(tzinfo=timezone.utc)

        base_hours = float(await self.repo.get_setting("free_spin_hours", 6))
        is_vip = await self.repo.is_user_vip(user)
        cooldown_hours = base_hours / 2.0 if is_vip else base_hours
        ready_at = last_spin + timedelta(hours=cooldown_hours)
        remaining = int((ready_at - datetime.now(timezone.utc)).total_seconds())
        return max(0, remaining)

    async def open_chest(
        self,
        user_id: int,
        chest_type: str,
        *,
        from_stars: bool = False,
        stars_paid: int = 0,
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """
        Opens a chest ('free', 'standard', 'premium').
        Returns (status, payload_dict).
        status: 'ok', 'empty_catalog', 'cooldown', 'insufficient_coins', 'insufficient_gems', 'user_not_found'
        """
        user = await self.repo.get_user(user_id)
        if user is None:
            return "user_not_found", None
        if await self.repo.count_active_cards() == 0:
            return "empty_catalog", None

        cost_coins = 0
        cost_gems = 0
        use_free_cooldown = False
        use_bonus_spin = False
        allowed_rarities: List[str] = list(RARITY_ORDER)

        if chest_type == "free":
            if user["free_spins_bonus"] > 0:
                use_bonus_spin = True
            else:
                remaining = await self.get_free_spin_remaining_seconds(user)
                if remaining > 0:
                    return "cooldown", {"remaining": remaining}
                use_free_cooldown = True
        elif chest_type == "standard":
            cost_coins = int(await self.repo.get_setting("standard_chest_coins", 250))
            if user["coins"] < cost_coins:
                return "insufficient_coins", {"need": cost_coins}
        elif chest_type == "premium":
            allowed_rarities = ["epic", "legendary", "mythic"]
            if not from_stars:
                cost_gems = int(await self.repo.get_setting("premium_chest_gems", 40))
                if user["gems"] < cost_gems:
                    return "insufficient_gems", {"need": cost_gems}
        else:
            raise ValueError(f"Unknown chest type: {chest_type}")

        pity_threshold = int(await self.repo.get_setting("pity_threshold", 30))
        current_pity = int(user["pity_counter"])
        next_pity = current_pity + 1
        drop_rates = await self.repo.get_drop_rates()

        was_pity = False
        if next_pity >= pity_threshold:
            chosen_rarity = roll_rarity(drop_rates, ["legendary", "mythic"])
            was_pity = True
        else:
            chosen_rarity = roll_rarity(drop_rates, allowed_rarities)

        card = await self.repo.get_random_card_by_rarities([chosen_rarity])
        if card is None:
            card = await self.repo.get_random_card_by_rarities(allowed_rarities)
        if card is None:
            return "empty_catalog", None

        actual_rarity = card["rarity"]
        new_pity_counter = 0 if actual_rarity in ("legendary", "mythic") else next_pity

        try:
            user_card, is_duplicate = await self.repo.record_chest_opening(
                user_id=user_id,
                chest_type=chest_type,
                card_id=card["id"],
                rarity=actual_rarity,
                was_pity=was_pity,
                new_pity_counter=new_pity_counter,
                cost_coins=cost_coins,
                cost_gems=cost_gems,
                cost_stars=stars_paid,
                use_free_cooldown=use_free_cooldown,
                use_bonus_spin=use_bonus_spin,
            )
        except ValueError as exc:
            err = str(exc)
            if err == "insufficient_coins":
                return "insufficient_coins", {"need": cost_coins}
            if err == "insufficient_gems":
                return "insufficient_gems", {"need": cost_gems}
            return "cooldown", {"remaining": 60}

        if user_card is None:
            return "user_not_found", None

        return "ok", {
            "card": user_card,
            "is_duplicate": is_duplicate,
            "was_pity": was_pity,
            "pity_counter": new_pity_counter,
            "pity_threshold": pity_threshold,
            "chest_type": chest_type,
        }

    async def open_banner_chest(
        self,
        user_id: int,
        banner: Dict[str, Any],
        p2repo: Any,
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Opens a Limited Event Banner chest with boosted chance for banner anime cards."""
        user = await self.repo.get_user(user_id)
        if user is None:
            return "user_not_found", None
        cost_gems = int(banner.get("cost_gems", 30))
        if user["gems"] < cost_gems:
            return "insufficient_gems", {"need": cost_gems}
        if await self.repo.count_active_cards() == 0:
            return "empty_catalog", None

        pity_threshold = int(await self.repo.get_setting("pity_threshold", 30))
        next_pity = int(user["pity_counter"]) + 1
        drop_rates = await self.repo.get_drop_rates()
        was_pity = next_pity >= pity_threshold
        chosen_rarity = roll_rarity(drop_rates, ["legendary", "mythic"] if was_pity else list(RARITY_ORDER))

        # Rate-up boost: e.g. 2.0x -> ~65% chance to draw from the featured anime pool
        mult = float(banner.get("rate_multiplier", 2.0))
        featured_prob = min(0.80, 0.35 * mult)
        card = None
        if random.random() < featured_prob:
            card = await p2repo.get_random_card_by_anime_and_rarities(str(banner["anime_title"]), [chosen_rarity])
        if card is None:
            card = await self.repo.get_random_card_by_rarities([chosen_rarity])
        if card is None:
            return "empty_catalog", None

        new_pity = 0 if card["rarity"] in ("legendary", "mythic") else next_pity
        try:
            user_card, is_duplicate = await self.repo.record_chest_opening(
                user_id=user_id,
                chest_type="banner",
                card_id=card["id"],
                rarity=card["rarity"],
                was_pity=was_pity,
                new_pity_counter=new_pity,
                cost_gems=cost_gems,
            )
        except ValueError:
            return "insufficient_gems", {"need": cost_gems}
        if user_card is None:
            return "user_not_found", None
        return "ok", {
            "card": user_card,
            "is_duplicate": is_duplicate,
            "was_pity": was_pity,
            "pity_counter": new_pity,
            "pity_threshold": pity_threshold,
            "chest_type": "banner",
        }
