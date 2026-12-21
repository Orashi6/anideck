from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import asyncpg

logger = logging.getLogger(__name__)


class Database:
    """Async PostgreSQL connection pool manager with schema initialization."""

    def __init__(self, dsn: str, min_size: int = 2, max_size: int = 12) -> None:
        self._dsn = dsn
        self._min_size = min_size
        self._max_size = max_size
        self._pool: Optional[asyncpg.Pool] = None

    @property
    def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("Database pool has not been initialized. Call connect() first.")
        return self._pool

    async def connect(self) -> None:
        if self._pool is not None:
            return
        self._pool = await asyncpg.create_pool(
            dsn=self._dsn,
            min_size=self._min_size,
            max_size=self._max_size,
            command_timeout=30.0,
        )
        logger.info("PostgreSQL connection pool initialized (min=%s, max=%s)", self._min_size, self._max_size)

    async def init_schema(self, schema_path: Path) -> None:
        sql = schema_path.read_text(encoding="utf-8")
        async with self.pool.acquire() as conn:
            await conn.execute(sql)
        logger.info("Database schema verified from %s", schema_path.name)

    async def run_migrations(self, migrations_dir: Path) -> None:
        if not migrations_dir.exists():
            return
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version    TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            applied = {
                row["version"]
                for row in await conn.fetch("SELECT version FROM schema_migrations")
            }
            for sql_file in sorted(migrations_dir.glob("*.sql")):
                version = sql_file.name
                if version in applied:
                    continue
                sql = sql_file.read_text(encoding="utf-8")
                async with conn.transaction():
                    await conn.execute(sql)
                    await conn.execute(
                        "INSERT INTO schema_migrations (version) VALUES ($1) ON CONFLICT (version) DO NOTHING",
                        version,
                    )
                logger.info("Applied migration: %s", version)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
            logger.info("PostgreSQL connection pool closed")
