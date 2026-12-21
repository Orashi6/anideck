from __future__ import annotations

import csv
import hashlib
import json
import logging
import shutil
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from config import RARITY_ORDER
from database.repositories import Repository
from services.jikan_sync import generate_balanced_stats, infer_element_and_class

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def _pick_field(row: Dict[str, str], candidates: Iterable[str], default: str = "") -> str:
    lowered = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
    for cand in candidates:
        if cand in lowered and lowered[cand]:
            return lowered[cand]
    return default


def _assign_rarity_by_hash(key: str) -> str:
    h = int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16) % 1000
    # Matches default RPG distribution: 55% / 25% / 13% / 5.5% / 1.5%
    if h < 550:
        return "common"
    if h < 800:
        return "rare"
    if h < 930:
        return "epic"
    if h < 985:
        return "legendary"
    return "mythic"


def _normalize_name(raw: str) -> str:
    cleaned = raw.replace("_", " ").replace("-", " ").strip()
    return " ".join(part.capitalize() for part in cleaned.split())


class KaggleImportService:
    """
    Imports anime characters from the Kaggle dataset:
        kagglehub.dataset_download("syahrulapriansyah2/anime-characters")

    Handles both tabular datasets (CSV / JSON) and image-folder layouts.
    """

    def __init__(self, repo: Repository, cache_dir: Path) -> None:
        self.repo = repo
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def download_dataset(self, dataset_slug: str = "syahrulapriansyah2/anime-characters") -> Path:
        import kagglehub

        downloaded_path = kagglehub.dataset_download(dataset_slug)
        logger.info("Kaggle dataset downloaded to: %s", downloaded_path)
        return Path(downloaded_path)

    def _copy_image_to_cache(self, src: Path, external_key: str) -> Optional[str]:
        if not src.exists() or not src.is_file():
            return None
        digest = hashlib.sha1(external_key.encode("utf-8")).hexdigest()
        dest = self.cache_dir / f"kaggle_{digest}{src.suffix.lower()}"
        if not dest.exists():
            try:
                shutil.copy2(src, dest)
            except OSError as exc:
                logger.warning("Failed copying Kaggle image %s: %s", src, exc)
                return None
        return str(dest)

    async def import_from_path(self, dataset_path: Path, limit: Optional[int] = None) -> Tuple[int, int]:
        if not dataset_path.exists():
            raise FileNotFoundError(f"Dataset path not found: {dataset_path}")

        csv_files = sorted(dataset_path.rglob("*.csv"))
        json_files = sorted(dataset_path.rglob("*.json"))

        if csv_files:
            return await self._import_csv(csv_files[0], dataset_path, limit=limit)
        if json_files:
            return await self._import_json(json_files[0], dataset_path, limit=limit)
        return await self._import_image_folders(dataset_path, limit=limit)

    async def _import_csv(self, csv_path: Path, root: Path, limit: Optional[int]) -> Tuple[int, int]:
        imported = 0
        errors = 0
        with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            reader = csv.DictReader(f)
            for idx, row in enumerate(reader):
                if limit is not None and imported >= limit:
                    break
                name = _pick_field(row, ("name", "character", "character_name", "title", "full_name"))
                if not name:
                    errors += 1
                    continue
                anime = _pick_field(row, ("anime", "anime_title", "series", "show", "source"), default="Anime")
                desc = _pick_field(row, ("description", "about", "bio", "info"), default="")
                image_url = _pick_field(row, ("image_url", "image", "img", "url", "picture"))
                raw_rarity = _pick_field(row, ("rarity",)).lower()
                external_key = f"kaggle:{anime.lower()}:{name.lower()}:{idx}"

                image_local: Optional[str] = None
                if image_url and not image_url.startswith(("http://", "https://")):
                    candidate = (root / image_url).resolve()
                    if candidate.exists():
                        image_local = self._copy_image_to_cache(candidate, external_key)
                        image_url = ""

                rarity = raw_rarity if raw_rarity in RARITY_ORDER else _assign_rarity_by_hash(external_key)
                element, char_class = infer_element_and_class(name, f"{anime} {desc}")
                stats = generate_balanced_stats(rarity, char_class)

                try:
                    await self.repo.upsert_card(
                        external_key=external_key,
                        name=name[:80],
                        anime_title=anime[:80],
                        description_uz=desc[:240] or f"{anime} qahramoni.",
                        description_ru=desc[:240] or f"Герой из аниме {anime}.",
                        rarity=rarity,
                        element=element,
                        char_class=char_class,
                        base_hp=stats["hp"],
                        base_atk=stats["atk"],
                        base_def=stats["def"],
                        base_spd=stats["spd"],
                        image_url=image_url or None,
                        image_local=image_local,
                        source="kaggle",
                    )
                    imported += 1
                except Exception as exc:
                    logger.warning("CSV row %s import failed: %s", idx, exc)
                    errors += 1
        return imported, errors

    async def _import_json(self, json_path: Path, root: Path, limit: Optional[int]) -> Tuple[int, int]:
        imported = 0
        errors = 0
        data = json.loads(json_path.read_text(encoding="utf-8", errors="replace"))
        items: List[Dict[str, str]] = data if isinstance(data, list) else data.get("data", [])
        for idx, raw in enumerate(items):
            if limit is not None and imported >= limit:
                break
            if not isinstance(raw, dict):
                errors += 1
                continue
            row = {str(k): str(v) for k, v in raw.items() if v is not None}
            name = _pick_field(row, ("name", "character", "character_name", "title"))
            if not name:
                errors += 1
                continue
            anime = _pick_field(row, ("anime", "anime_title", "series"), default="Anime")
            desc = _pick_field(row, ("description", "about", "bio"), default="")
            image_url = _pick_field(row, ("image_url", "image", "img", "url"))
            external_key = f"kaggle:{anime.lower()}:{name.lower()}:{idx}"
            image_local: Optional[str] = None
            if image_url and not image_url.startswith(("http://", "https://")):
                candidate = (root / image_url).resolve()
                if candidate.exists():
                    image_local = self._copy_image_to_cache(candidate, external_key)
                    image_url = ""
            rarity = _assign_rarity_by_hash(external_key)
            element, char_class = infer_element_and_class(name, f"{anime} {desc}")
            stats = generate_balanced_stats(rarity, char_class)
            try:
                await self.repo.upsert_card(
                    external_key=external_key,
                    name=name[:80],
                    anime_title=anime[:80],
                    description_uz=desc[:240] or f"{anime} qahramoni.",
                    description_ru=desc[:240] or f"Герой из аниме {anime}.",
                    rarity=rarity,
                    element=element,
                    char_class=char_class,
                    base_hp=stats["hp"],
                    base_atk=stats["atk"],
                    base_def=stats["def"],
                    base_spd=stats["spd"],
                    image_url=image_url or None,
                    image_local=image_local,
                    source="kaggle",
                )
                imported += 1
            except Exception as exc:
                logger.warning("JSON item %s import failed: %s", idx, exc)
                errors += 1
        return imported, errors

    async def _import_image_folders(self, root: Path, limit: Optional[int]) -> Tuple[int, int]:
        """Handles folder-per-character or flat image collections."""
        imported = 0
        errors = 0
        images = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS)
        seen_names = set()
        for img_path in images:
            if limit is not None and imported >= limit:
                break
            rel = img_path.relative_to(root)
            if len(rel.parts) >= 2:
                anime_title = _normalize_name(rel.parts[-3]) if len(rel.parts) >= 3 else "Anime"
                char_name = _normalize_name(rel.parts[-2])
            else:
                anime_title = "Anime"
                char_name = _normalize_name(img_path.stem)
            if not char_name or char_name.lower() in seen_names:
                continue
            seen_names.add(char_name.lower())
            external_key = f"kaggle:img:{anime_title.lower()}:{char_name.lower()}"
            image_local = self._copy_image_to_cache(img_path, external_key)
            rarity = _assign_rarity_by_hash(external_key)
            element, char_class = infer_element_and_class(char_name, anime_title)
            stats = generate_balanced_stats(rarity, char_class)
            try:
                await self.repo.upsert_card(
                    external_key=external_key,
                    name=char_name[:80],
                    anime_title=anime_title[:80],
                    description_uz=f"{anime_title} olamidan {char_name}.",
                    description_ru=f"{char_name} из мира {anime_title}.",
                    rarity=rarity,
                    element=element,
                    char_class=char_class,
                    base_hp=stats["hp"],
                    base_atk=stats["atk"],
                    base_def=stats["def"],
                    base_spd=stats["spd"],
                    image_local=image_local,
                    source="kaggle",
                )
                imported += 1
            except Exception as exc:
                logger.warning("Image %s import failed: %s", img_path, exc)
                errors += 1
        return imported, errors
