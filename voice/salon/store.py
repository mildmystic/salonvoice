"""Saves calls and transcript lines to Postgres. A database problem never stops a call."""

import os
from typing import Any

from loguru import logger

# Phase 2 moves these tables to Alembic migrations.
SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id BIGSERIAL PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS call_turns (
    id BIGSERIAL PRIMARY KEY,
    call_id BIGINT NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    stt_ms INT,
    llm_ms INT,
    tts_ms INT,
    total_ms INT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


class CallStore:
    def __init__(self) -> None:
        self._pool: Any = None
        self._call_id: int | None = None

    async def start(self) -> None:
        try:
            import asyncpg

            self._pool = await asyncpg.create_pool(
                host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
                port=int(os.getenv("POSTGRES_PORT", "5433")),
                user=os.environ["POSTGRES_USER"],
                password=os.environ["POSTGRES_PASSWORD"],
                database=os.environ["POSTGRES_DB"],
                min_size=1,
                max_size=2,
                timeout=5,
            )
            await self._pool.execute(SCHEMA)
            self._call_id = await self._pool.fetchval(
                "INSERT INTO calls DEFAULT VALUES RETURNING id"
            )
            logger.info(f"Saving this call as id {self._call_id}")
        except Exception as error:
            logger.error(f"Transcript will NOT be saved, database problem: {error!r}")

    async def add_turn(self, row: dict[str, Any]) -> None:
        if self._call_id is None:
            return
        try:
            await self._pool.execute(
                "INSERT INTO call_turns (call_id, role, text, stt_ms, llm_ms, tts_ms, total_ms)"
                " VALUES ($1, $2, $3, $4, $5, $6, $7)",
                self._call_id,
                row["role"],
                row["text"],
                row.get("stt_ms"),
                row.get("llm_ms"),
                row.get("tts_ms"),
                row.get("total_ms"),
            )
        except Exception as error:
            logger.error(f"Could not save a transcript line: {error!r}")

    async def close(self) -> None:
        if self._pool is None:
            return
        try:
            if self._call_id is not None:
                await self._pool.execute(
                    "UPDATE calls SET ended_at = now() WHERE id = $1", self._call_id
                )
        finally:
            await self._pool.close()
