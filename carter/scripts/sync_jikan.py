"""
Standalone CLI script to populate PostgreSQL with anime characters from Jikan API v4.

Usage:
    python scripts/sync_jikan.py --limit 60 --start-page 1
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import load_config
from database.pool import Database
from database.repositories import Repository
from services.jikan_sync import JikanSyncService


async def run(limit: int, start_page: int, no_images: bool) -> None:
    config = load_config()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-8s | %(message)s")

    db = Database(config.database_url)
    await db.connect()
    await db.init_schema(config.schema_path)
    repo = Repository(db.pool)

    sync = JikanSyncService(
        repo=repo,
        base_url=config.jikan_base_url,
        delay_sec=config.jikan_delay_sec,
        cache_dir=config.cards_cache_dir,
    )
    imported, errors = await sync.sync_top_characters(
        limit=limit,
        start_page=start_page,
        download_images=not no_images,
    )
    logging.info("Jikan sync complete: imported=%s, errors=%s", imported, errors)
    await db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync anime characters from Jikan API v4 into PostgreSQL")
    parser.add_argument("--limit", type=int, default=50, help="Maximum number of characters to fetch")
    parser.add_argument("--start-page", type=int, default=1, help="Starting Jikan top-characters page")
    parser.add_argument("--no-images", action="store_true", help="Skip downloading images locally")
    args = parser.parse_args()
    asyncio.run(run(args.limit, args.start_page, args.no_images))


if __name__ == "__main__":
    main()
