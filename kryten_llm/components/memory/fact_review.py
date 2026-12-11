"""Small durable inbox for grounded candidates that require an operator decision."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

from kryten_llm.components.memory.extractor import ExtractedFact
from kryten_llm.components.memory.grounded_extractor import FactSource, PendingFact, source_id
from kryten_llm.components.memory.safety import is_safe_message
from kryten_llm.models.config import GroundedExtractionConfig

_SCHEMA = """
CREATE TABLE IF NOT EXISTS fact_review (
    id TEXT PRIMARY KEY,
    user_key TEXT NOT NULL,
    expires REAL NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS fact_review_user ON fact_review (user_key, expires);
CREATE TABLE IF NOT EXISTS fact_review_resolved (
    id TEXT PRIMARY KEY,
    user_key TEXT NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS fact_review_epoch (
    user_key TEXT PRIMARY KEY,
    epoch INTEGER NOT NULL
);
"""


class FactReviewQueue:
    def __init__(self, path: str, days: int) -> None:
        self.path = Path(path)
        self.ttl = days * 86400

    @classmethod
    def from_config(cls, settings: GroundedExtractionConfig, bot: str) -> FactReviewQueue | None:
        path = settings.review_path or f"./data/fact-review-{source_id(bot)[:12]}.sqlite3"
        if not settings.enabled and not settings.review_path and not Path(path).is_file():
            return None
        return cls(path, settings.review_retention_days)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.execute("PRAGMA secure_delete = ON")
        conn.executescript(_SCHEMA)
        return conn

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            now = time.time()
            conn.execute("DELETE FROM fact_review WHERE expires <= ?", (now,))
            conn.execute("DELETE FROM fact_review_resolved WHERE expires <= ?", (now,))
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _epoch(conn: sqlite3.Connection, user: str) -> int:
        row = conn.execute(
            "SELECT epoch FROM fact_review_epoch WHERE user_key = ?", (user.casefold(),)
        ).fetchone()
        return row[0] if row else 0

    async def snapshot(self, users: Iterable[str]) -> dict[str, int]:
        def read() -> dict[str, int]:
            with self._transaction() as conn:
                return {user: self._epoch(conn, user) for user in users}

        return await asyncio.to_thread(read)

    async def enqueue(self, pending: list[PendingFact], epochs: dict[str, int]) -> None:
        if not pending:
            return

        def write() -> None:
            with self._transaction() as conn:
                for item in pending:
                    if epochs.get(item.user) != self._epoch(conn, item.user):
                        continue
                    conn.execute(
                        """INSERT OR IGNORE INTO fact_review SELECT ?, ?, ?, ?
                           WHERE NOT EXISTS (SELECT 1 FROM fact_review_resolved WHERE id = ?)""",
                        (
                            item.id,
                            item.user.casefold(),
                            time.time() + self.ttl,
                            json.dumps(asdict(item), ensure_ascii=False),
                            item.id,
                        ),
                    )
                    conn.execute(
                        """DELETE FROM fact_review WHERE user_key = ? AND id IN (
                           SELECT id FROM fact_review WHERE user_key = ?
                           ORDER BY expires DESC, id DESC LIMIT -1 OFFSET 100)""",
                        (item.user.casefold(), item.user.casefold()),
                    )

        await asyncio.to_thread(write)

    async def list(self, user: str, limit: int = 30) -> list[dict[str, Any]]:
        def read() -> list[dict[str, Any]]:
            with self._transaction() as conn:
                rows = conn.execute(
                    """SELECT id, expires, payload FROM fact_review WHERE user_key = ?
                       ORDER BY expires DESC, id DESC LIMIT ?""",
                    (user.casefold(), max(1, min(limit, 100))),
                ).fetchall()
                return [
                    {"id": id, "expires_unix": expires, **json.loads(data)}
                    for id, expires, data in rows
                ]

        return await asyncio.to_thread(read)

    @staticmethod
    def _resolve(conn: sqlite3.Connection, id: str) -> bool:
        conn.execute(
            """INSERT OR IGNORE INTO fact_review_resolved
               SELECT id, user_key, expires FROM fact_review WHERE id = ?""",
            (id,),
        )
        return conn.execute("DELETE FROM fact_review WHERE id = ?", (id,)).rowcount == 1

    async def dismiss(self, id: str) -> bool:
        def write() -> bool:
            with self._transaction() as conn:
                return self._resolve(conn, id)

        return await asyncio.to_thread(write)

    async def forget(self, user: str) -> None:
        def write() -> None:
            with self._transaction() as conn:
                key = user.casefold()
                conn.execute("DELETE FROM fact_review WHERE user_key = ?", (key,))
                conn.execute("DELETE FROM fact_review_resolved WHERE user_key = ?", (key,))
                conn.execute(
                    """INSERT INTO fact_review_epoch VALUES (?, 1)
                       ON CONFLICT(user_key) DO UPDATE SET epoch = epoch + 1""",
                    (key,),
                )

        await asyncio.to_thread(write)

    async def approve(
        self,
        id: str,
        message_id: str,
        quote: str,
        summary: str | None,
        persist: Callable[[ExtractedFact], Awaitable[bool]],
    ) -> bool:
        # Serialize operator decisions and erasure until the existing writer succeeds.
        # The writer's deterministic fact ID and source dedup make a retry safe.
        with self._transaction() as conn:
            row = conn.execute("SELECT payload FROM fact_review WHERE id = ?", (id,)).fetchone()
            if row is None:
                return False
            draft = json.loads(row[0])
            source = next(
                (
                    FactSource(**item)
                    for item in draft["sources"]
                    if item["id"] == message_id and item["user"] == draft["user"]
                ),
                None,
            )
            claim = (summary if summary is not None else draft["claim"]).strip()
            if (
                source is None
                or not quote.strip()
                or len(quote) > 600
                or quote not in source.text
                or not 1 <= len(claim) <= 240
                or not is_safe_message(claim)
            ):
                raise ValueError(
                    "Approval requires an exact quote from an eligible source and a safe claim"
                )
            persisted = await persist(
                ExtractedFact(
                    draft["user"], draft["category"], claim, 1.0, 0.5, source.evidence(quote, 0)
                )
            )
            if not persisted:
                raise ValueError("The fact store did not accept the claim")
            return self._resolve(conn, id)
