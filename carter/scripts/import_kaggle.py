"""
Standalone CLI script to download and import the Kaggle dataset:
    syahrulapriansyah2/anime-characters

Usage:
    python scripts/import_kaggle.py --limit 200
    python scripts/import_kaggle.py --path /path/to/downloaded/dataset --limit 200
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import load_config
from database.pool import Database
from database.repositories import Repository
from services.kaggle_sync import KaggleImportService


async def run(local_path: Optional[str], dataset: str, limit: Optional[int]) -> None:
    config = load_config()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-8s | %(message)s")

    db = Database(config.database_url)
    await db.connect()
    await db.init_schema(config.schema_path)
    repo = Repository(db.pool)

    service = KaggleImportService(repo=repo, cache_dir=config.cards_cache_dir)
    if local_path:
        dataset_path = Path(local_path)
    else:
        dataset_path = service.download_dataset(dataset)
    print("Path to dataset files:", dataset_path)

    imported, errors = await service.import_from_path(dataset_path, limit=limit)
    logging.info("Kaggle import complete: imported=%s, errors=%s", imported, errors)
    await db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Import anime characters from Kaggle into PostgreSQL")
    parser.add_argument("--dataset", type=str, default="syahrulapriansyah2/anime-characters")
    parser.add_argument("--path", type=str, default=None, help="Existing local dataset folder path")
    parser.add_argument("--limit", type=int, default=None, help="Optional cap on imported cards")
    args = parser.parse_args()
    asyncio.run(run(args.path, args.dataset, args.limit))


if __name__ == "__main__":
    main()
