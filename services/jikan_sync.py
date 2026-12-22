from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import random
from pathlib import Path
from typing import Dict, Optional, Tuple

import aiohttp
from PIL import Image

from config import CLASSES, ELEMENTS
from database.repositories import Repository

logger = logging.getLogger(__name__)


def classify_rarity_by_favorites(favorites: int) -> str:
    if favorites >= 45000:
        return "mythic"
    if favorites >= 18000:
        return "legendary"
    if favorites >= 6000:
        return "epic"
    if favorites >= 1500:
        return "rare"
    return "common"


def generate_balanced_stats(rarity: str, char_class: str) -> Dict[str, int]:
    ranges: Dict[str, Tuple[int, int]] = {
        "common": (520, 660),
        "rare": (650, 800),
        "epic": (780, 960),
        "legendary": (940, 1180),
        "mythic": (1160, 1420),
    }
    atk_ranges: Dict[str, Tuple[int, int]] = {
        "common": (110, 145),
        "rare": (140, 185),
        "epic": (180, 235),
        "legendary": (230, 295),
        "mythic": (290, 365),
    }
    def_ranges: Dict[str, Tuple[int, int]] = {
        "common": (75, 105),
        "rare": (100, 135),
        "epic": (130, 175),
        "legendary": (170, 220),
        "mythic": (215, 275),
    }
    spd_ranges: Dict[str, Tuple[int, int]] = {
        "common": (70, 100),
        "rare": (95, 125),
        "epic": (120, 155),
        "legendary": (150, 190),
        "mythic": (185, 235),
    }

    hp = random.randint(*ranges[rarity])
    atk = random.randint(*atk_ranges[rarity])
    defense = random.randint(*def_ranges[rarity])
    spd = random.randint(*spd_ranges[rarity])

    # Apply subtle class specialization
    if char_class == "tank":
        hp = int(hp * 1.18)
        defense = int(defense * 1.18)
        atk = int(atk * 0.90)
    elif char_class == "assassin":
        spd = int(spd * 1.20)
        atk = int(atk * 1.12)
        hp = int(hp * 0.88)
    elif char_class == "mage":
        atk = int(atk * 1.18)
        defense = int(defense * 0.88)
    elif char_class == "archer":
        spd = int(spd * 1.12)
        atk = int(atk * 1.08)
    elif char_class == "support":
        hp = int(hp * 1.10)
        spd = int(spd * 1.08)

    return {"hp": hp, "atk": atk, "def": defense, "spd": spd}


def infer_element_and_class(seed_text: str, about_text: str) -> Tuple[str, str]:
    blob = f"{seed_text} {about_text}".lower()
    element = None
    if any(w in blob for w in ("fire", "flame", "dragon", "burn", "inferno")):
        element = "fire"
    elif any(w in blob for w in ("water", "ice", "ocean", "rain", "frost")):
        element = "water"
    elif any(w in blob for w in ("wind", "storm", "air", "sky", "lightning")):
        element = "wind"
    elif any(w in blob for w in ("earth", "stone", "rock", "forest", "nature")):
        element = "earth"
    elif any(w in blob for w in ("light", "angel", "holy", "sun", "shine")):
        element = "light"
    elif any(w in blob for w in ("dark", "shadow", "demon", "curse", "death")):
        element = "dark"

    char_class = None
    if any(w in blob for w in ("assassin", "ninja", "rogue", "stealth", "blade")):
        char_class = "assassin"
    elif any(w in blob for w in ("mage", "wizard", "magic", "sorcer", "alchem")):
        char_class = "mage"
    elif any(w in blob for w in ("archer", "sniper", "bow", "gun", "marksman")):
        char_class = "archer"
    elif any(w in blob for w in ("shield", "guard", "giant", "armor", "titan")):
        char_class = "tank"
    elif any(w in blob for w in ("heal", "doctor", "support", "priest", "medic")):
        char_class = "support"
    elif any(w in blob for w in ("sword", "warrior", "fighter", "knight", "samurai")):
        char_class = "warrior"

    h = int(hashlib.sha256(seed_text.encode("utf-8")).hexdigest(), 16)
    if element is None:
        element = ELEMENTS[h % len(ELEMENTS)]
    if char_class is None:
        char_class = CLASSES[(h >> 8) % len(CLASSES)]
    return element, char_class


def _short_bio(about: str, limit: int = 240) -> str:
    cleaned = " ".join((about or "").split())
    if not cleaned:
        return ""
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


class JikanSyncService:
    """Async Jikan API v4 client that fetches popular anime characters & caches images locally."""

    def __init__(
        self,
        repo: Repository,
        base_url: str = "https://api.jikan.moe/v4",
        delay_sec: float = 0.75,
        cache_dir: Optional[Path] = None,
    ) -> None:
        self.repo = repo
        self.base_url = base_url.rstrip("/")
        self.delay_sec = max(0.35, delay_sec)
        self.cache_dir = cache_dir
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    async def _download_image(self, session: aiohttp.ClientSession, url: Optional[str]) -> Optional[str]:
        if not url or not self.cache_dir:
            return None
        digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
        dest = self.cache_dir / f"{digest}.jpg"
        if dest.exists():
            return str(dest)
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status == 200:
                    raw = await resp.read()
                    img = Image.open(io.BytesIO(raw)).convert("RGB")
                    img.save(dest, format="JPEG", quality=88)
                    return str(dest)
        except Exception as exc:
            logger.debug("Image download failed for %s: %s: %s", url, type(exc).__name__, exc)
        return None

    async def _fetch_json_with_retry(
        self,
        session: aiohttp.ClientSession,
        url: str,
        retries: int = 3,
    ) -> Optional[dict]:
        for attempt in range(1, retries + 1):
            try:
                async with session.get(url) as resp:
                    if resp.status == 429:
                        wait = 3.0 * attempt
                        logger.warning("Jikan rate limit (429) on %s, sleeping %.1fs...", url, wait)
                        await asyncio.sleep(wait)
                        continue
                    if resp.status != 200:
                        logger.warning("Jikan returned HTTP %s on %s (attempt %s/%s)", resp.status, url, attempt, retries)
                        if attempt < retries:
                            await asyncio.sleep(2.0 * attempt)
                            continue
                        return None
                    return await resp.json()
            except Exception as exc:
                logger.warning(
                    "Failed Jikan request %s (attempt %s/%s): %s: %s",
                    url,
                    attempt,
                    retries,
                    type(exc).__name__,
                    exc,
                )
                if attempt < retries:
                    await asyncio.sleep(2.0 * attempt)
        return None

    async def sync_from_anilist(
        self,
        limit: int = 25,
        start_page: int = 1,
        download_images: bool = True,
    ) -> Tuple[int, int]:
        """Fast GraphQL fallback via AniList (1 request per 50 characters)."""
        imported = 0
        errors = 0
        page = start_page
        query = """
        query ($page: Int, $perPage: Int) {
          Page(page: $page, perPage: $perPage) {
            pageInfo { hasNextPage }
            characters(sort: FAVOURITES_DESC) {
              id
              favourites
              description(asHtml: false)
              name { full }
              image { large }
              media(sort: POPULARITY_DESC, type: ANIME, perPage: 1) {
                nodes { title { romaji english } }
              }
            }
          }
        }
        """
        timeout = aiohttp.ClientTimeout(total=35, connect=15)
        async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "AnimeCardRPGBot/1.0"}) as session:
            while imported + errors < limit:
                per_page = min(50, max(1, limit - (imported + errors)))
                try:
                    async with session.post(
                        "https://graphql.anilist.co",
                        json={"query": query, "variables": {"page": page, "perPage": per_page}},
                    ) as resp:
                        if resp.status == 429:
                            await asyncio.sleep(3.0)
                            continue
                        if resp.status != 200:
                            logger.error("AniList HTTP %s", resp.status)
                            errors += 1
                            break
                        payload = await resp.json()
                except Exception as exc:
                    logger.error("Failed AniList request: %s: %s", type(exc).__name__, exc)
                    errors += 1
                    break

                page_data = (payload.get("data") or {}).get("Page") or {}
                chars = page_data.get("characters") or []
                if not chars:
                    break

                for item in chars:
                    if imported + errors >= limit:
                        break
                    name = ((item.get("name") or {}).get("full") or "").strip()
                    char_id = item.get("id")
                    if not char_id or not name:
                        errors += 1
                        continue
                    try:
                        media_nodes = ((item.get("media") or {}).get("nodes") or [])
                        anime_title = "Anime"
                        if media_nodes:
                            t = media_nodes[0].get("title") or {}
                            anime_title = t.get("english") or t.get("romaji") or "Anime"
                        about = (item.get("description") or "").replace("__", "").replace("~!", "").replace("!~", "")
                        favorites = int(item.get("favourites") or 0)
                        image_url = (item.get("image") or {}).get("large")
                        image_local = await self._download_image(session, image_url) if download_images else None

                        # Balanced distribution across top AniList characters
                        if favorites >= 25000:
                            rarity = "mythic"
                        elif favorites >= 14000:
                            rarity = "legendary"
                        elif favorites >= 8000:
                            rarity = "epic"
                        elif favorites >= 4000:
                            rarity = "rare"
                        else:
                            rarity = "common"

                        element, char_class = infer_element_and_class(name, about)
                        stats = generate_balanced_stats(rarity, char_class)
                        bio = _short_bio(about, 240)
                        await self.repo.upsert_card(
                            external_key=f"anilist:{char_id}",
                            name=name[:80],
                            anime_title=anime_title[:80],
                            description_uz=bio or f"{anime_title} olamidagi mashhur qahramon.",
                            description_ru=bio or f"Знаменитый герой из аниме {anime_title}.",
                            rarity=rarity,
                            element=element,
                            char_class=char_class,
                            base_hp=stats["hp"],
                            base_atk=stats["atk"],
                            base_def=stats["def"],
                            base_spd=stats["spd"],
                            image_url=image_url,
                            image_local=image_local,
                            favorites=favorites,
                            source="anilist",
                        )
                        imported += 1
                    except Exception as exc:
                        logger.warning("Failed importing anilist id=%s (%s): %s: %s", char_id, name, type(exc).__name__, exc)
                        errors += 1

                if not (page_data.get("pageInfo") or {}).get("hasNextPage"):
                    break
                page += 1
                await asyncio.sleep(0.5)

        if imported > 0:
            await self.rebalance_catalog_rarities()
        return imported, errors

    async def rebalance_catalog_rarities(self) -> int:
        """
        Distributes active catalog cards across all 5 rarity tiers by favorites rank
        so Gacha never falls back to legendary/mythic-only pools after top-character imports.
        Distribution: ~4% mythic, ~10% legendary, ~18% epic, ~28% rare, ~40% common.
        """
        rows = await self.repo.pool.fetch(
            "SELECT id, char_class, rarity FROM cards WHERE is_active = TRUE ORDER BY favorites DESC, id ASC"
        )
        total = len(rows)
        if total < 5:
            return 0
        from config import calc_power

        updated = 0
        mythic_cut = max(1, int(total * 0.04))
        legend_cut = max(mythic_cut + 1, int(total * 0.14))
        epic_cut = max(legend_cut + 1, int(total * 0.32))
        rare_cut = max(epic_cut + 1, int(total * 0.60))

        async with self.repo.pool.acquire() as conn:
            for idx, r in enumerate(rows, start=1):
                if idx <= mythic_cut:
                    new_rarity = "mythic"
                elif idx <= legend_cut:
                    new_rarity = "legendary"
                elif idx <= epic_cut:
                    new_rarity = "epic"
                elif idx <= rare_cut:
                    new_rarity = "rare"
                else:
                    new_rarity = "common"

                if r["rarity"] != new_rarity:
                    stats = generate_balanced_stats(new_rarity, r["char_class"])
                    power = calc_power(stats["hp"], stats["atk"], stats["def"], stats["spd"])
                    await conn.execute(
                        """
                        UPDATE cards
                        SET rarity = $2,
                            base_hp = $3,
                            base_atk = $4,
                            base_def = $5,
                            base_spd = $6,
                            base_power = $7
                        WHERE id = $1
                        """,
                        r["id"],
                        new_rarity,
                        stats["hp"],
                        stats["atk"],
                        stats["def"],
                        stats["spd"],
                        power,
                    )
                    updated += 1
        logger.info("Rebalanced %s/%s catalog cards across all 5 rarity tiers.", updated, total)
        return updated

    async def sync_top_characters(self, limit: int = 25, start_page: int = 1, download_images: bool = True) -> Tuple[int, int]:
        """Fetches top characters from Jikan API v4 with retries and automatic AniList fallback."""
        imported = 0
        errors = 0
        page = start_page

        timeout = aiohttp.ClientTimeout(total=45, connect=15)
        async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "AnimeCardRPGBot/1.0"}) as session:
            while imported + errors < limit:
                url = f"{self.base_url}/top/characters?page={page}&limit=25"
                payload = await self._fetch_json_with_retry(session, url, retries=3)
                if payload is None:
                    logger.warning("Jikan API unavailable — falling back to AniList GraphQL API...")
                    break

                items = payload.get("data") or []
                if not items:
                    break

                for item in items:
                    if imported + errors >= limit:
                        break
                    mal_id = item.get("mal_id")
                    name = (item.get("name") or "").strip()
                    if not mal_id or not name:
                        errors += 1
                        continue

                    try:
                        anime_title = "Anime"
                        about = item.get("about") or ""
                        await asyncio.sleep(self.delay_sec)
                        full_url = f"{self.base_url}/characters/{mal_id}/full"
                        full_payload = await self._fetch_json_with_retry(session, full_url, retries=2)
                        if full_payload:
                            fdata = full_payload.get("data") or {}
                            about = fdata.get("about") or about
                            animes = fdata.get("anime") or []
                            if animes:
                                anime_title = (animes[0].get("anime") or {}).get("title") or "Anime"

                        favorites = int(item.get("favorites") or 0)
                        image_url = ((item.get("images") or {}).get("jpg") or {}).get("image_url")
                        image_local = await self._download_image(session, image_url) if download_images else None

                        rarity = classify_rarity_by_favorites(favorites)
                        element, char_class = infer_element_and_class(name, about)
                        stats = generate_balanced_stats(rarity, char_class)
                        bio = _short_bio(about, 240)
                        desc_uz = bio or f"{anime_title} olamidagi mashhur qahramon."
                        desc_ru = bio or f"Знаменитый герой из аниме {anime_title}."

                        await self.repo.upsert_card(
                            mal_id=int(mal_id),
                            name=name,
                            anime_title=anime_title,
                            description_uz=desc_uz,
                            description_ru=desc_ru,
                            rarity=rarity,
                            element=element,
                            char_class=char_class,
                            base_hp=stats["hp"],
                            base_atk=stats["atk"],
                            base_def=stats["def"],
                            base_spd=stats["spd"],
                            image_url=image_url,
                            image_local=image_local,
                            favorites=favorites,
                            source="jikan",
                        )
                        imported += 1
                    except Exception as exc:
                        logger.warning("Failed importing mal_id=%s (%s): %s: %s", mal_id, name, type(exc).__name__, exc)
                        errors += 1

                if not (payload.get("pagination") or {}).get("has_next_page"):
                    break
                page += 1
                await asyncio.sleep(self.delay_sec)

        # Automatic AniList fallback if Jikan failed to import anything
        if imported == 0:
            a_imp, a_err = await self.sync_from_anilist(
                limit=limit,
                start_page=start_page,
                download_images=download_images,
            )
            return a_imp, a_err

        await self.rebalance_catalog_rarities()
        return imported, errors
