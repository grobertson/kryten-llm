"""Bot-owned v2 memory. The writer receives grounded evidence from trusted intake."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from importlib.resources import files
from typing import Any, Literal

import asyncpg

Kind = Literal["fact", "episode"]
DEFAULT_DAYS: dict[str, int] = {"fact": 90, "episode": 30}
MEMORY_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}")


class MemoryError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class SourceEvidence:
    source_id: str
    source_text: str
    quote: str


def digest(*parts: object) -> str:
    return sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


async def migrate_memory(connection: asyncpg.Connection) -> None:
    async with connection.transaction():
        await connection.execute("SELECT pg_advisory_xact_lock(1409404880, 3)")
        await connection.execute(files(__package__).joinpath("bot_memory.sql").read_text("utf-8"))


class BotMemory:
    def __init__(self, pool: asyncpg.Pool, bot: str) -> None:
        self.pool, self.bot = pool, bot

    async def _lock(self, conn: asyncpg.Connection) -> None:
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtext('llm-memory'), hashtext($1))", self.bot
        )

    async def _receipt(
        self,
        conn: asyncpg.Connection,
        room: str,
        operation: str,
        signature: str,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            "SELECT digest, result FROM llm_memory_operation WHERE (bot, room, operation_id) = ($1,$2,$3)",
            self.bot,
            room,
            operation,
        )
        if row is not None and row["digest"] != signature:
            raise MemoryError("conflict", "The request ID belongs to another mutation")
        return json.loads(row["result"]) if row else None

    async def _save_receipt(
        self,
        conn: asyncpg.Connection,
        room: str,
        operation: str,
        signature: str,
        result: dict[str, Any],
    ) -> None:
        await conn.execute(
            "INSERT INTO llm_memory_operation VALUES ($1,$2,$3,$4,$5::jsonb)",
            self.bot,
            room,
            operation,
            signature,
            json.dumps(result),
        )

    async def admit(
        self,
        room: str,
        record: str,
        kind: Kind,
        content: str,
        evidence: Sequence[SourceEvidence],
        subject_epochs: Mapping[str, int],
    ) -> bool:
        """Persist one claim or episode. Exact quotes are necessary alongside trusted attribution."""
        if (
            kind not in DEFAULT_DAYS
            or not MEMORY_ID.fullmatch(record)
            or not content.strip()
            or len(content) > 5000
            or "\x00" in content
        ):
            raise MemoryError("invalid_request", "Invalid memory record")
        if not 1 <= len(evidence) <= 12 or not 1 <= len(subject_epochs) <= 16:
            raise MemoryError(
                "invalid_request", "Memory requires source evidence and subject epochs"
            )
        if any(
            not item.source_id
            or len(item.source_id) > 256
            or not item.quote.strip()
            or len(item.quote) > 1000
            or item.quote not in item.source_text
            for item in evidence
        ):
            raise MemoryError("invalid_request", "A supporting quote is absent or invalid")
        if any(
            not person
            or len(person) > 256
            or "\x00" in person
            or type(epoch) is not int
            or not 0 <= epoch < 2**63
            for person, epoch in subject_epochs.items()
        ):
            raise MemoryError("invalid_request", "Invalid memory subject epoch")
        async with self.pool.acquire() as conn, conn.transaction():
            await self._lock(conn)
            epochs = await conn.fetch(
                "SELECT subject_id, epoch FROM llm_memory_epoch WHERE bot = $1 AND subject_id = ANY($2::text[])",
                self.bot,
                list(subject_epochs),
            )
            current = {row["subject_id"]: row["epoch"] for row in epochs}
            if any(
                current.get(person, 0) != supplied for person, supplied in subject_epochs.items()
            ):
                return False
            days = await conn.fetchval(
                "SELECT days FROM llm_memory_retention WHERE (bot, room, kind) = ($1,$2,$3)",
                self.bot,
                room,
                kind,
            )
            inserted = await conn.fetchval(
                """
                INSERT INTO llm_memory_record (bot, room, record_id, kind, expires_at)
                VALUES ($1,$2,$3,$4,transaction_timestamp() + $5::int * interval '1 day')
                ON CONFLICT DO NOTHING RETURNING true
                """,
                self.bot,
                room,
                record,
                kind,
                days or DEFAULT_DAYS[kind],
            )
            if not inserted:
                return False
            await conn.execute(
                """INSERT INTO llm_memory_revision (bot, room, record_id, revision, content)
                   VALUES ($1,$2,$3,1,$4)""",
                self.bot,
                room,
                record,
                content,
            )
            await conn.executemany(
                "INSERT INTO llm_memory_evidence VALUES ($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING",
                [(self.bot, room, record, item.source_id, item.quote) for item in evidence],
            )
            await conn.executemany(
                "INSERT INTO llm_memory_subject VALUES ($1,$2,$3,$4)",
                [(self.bot, room, record, person) for person in subject_epochs],
            )
            return True

    async def list(self, room: str, kind: Kind | None, before: int | None) -> dict[str, Any]:
        rows = await self.pool.fetch(
            """
            SELECT r.record_id, r.ordinal, r.kind, r.revision, r.created_at, r.expires_at, left(v.content,240) AS summary
            FROM llm_memory_record r JOIN llm_memory_revision v USING (bot, room, record_id, revision)
            WHERE (r.bot, r.room) = ($1,$2) AND r.state = 'active' AND r.expires_at > transaction_timestamp()
                AND ($3::text IS NULL OR r.kind = $3) AND ($4::bigint IS NULL OR r.ordinal < $4)
            ORDER BY r.ordinal DESC LIMIT 31
            """,
            self.bot,
            room,
            kind,
            before,
        )
        return {
            "records": [_timestamps(dict(row)) for row in rows[:30]],
            "older": str(rows[29]["ordinal"]) if len(rows) > 30 else None,
        }

    async def epoch(self, user: str) -> int:
        return int(
            await self.pool.fetchval(
                "SELECT epoch FROM llm_memory_epoch WHERE bot=$1 AND subject_id=$2",
                self.bot,
                user,
            )
            or 0
        )

    async def recall_personal(self, room: str, user: str, *, query: str = "") -> Sequence[str]:
        """Read the latest approved, active facts belonging solely to this speaker."""
        stop = {
            "what",
            "when",
            "where",
            "which",
            "that",
            "this",
            "with",
            "have",
            "your",
            "about",
            "would",
            "could",
            "should",
            "there",
            "they",
            "them",
            "just",
            "some",
            "said",
            "told",
            "know",
            "think",
            "really",
            "please",
            "faxheadroom",
            "hello",
            "thanks",
            "going",
            "today",
        }
        terms = [word for word in re.findall(r"[a-z0-9]{4,}", query.lower()) if word not in stop][
            :12
        ]
        if query and not terms:
            return []
        search = " | ".join(dict.fromkeys(terms))
        rows = await self.pool.fetch(
            """
            SELECT left(revision.content, 240) AS content
            FROM llm_memory_subject subject
            JOIN llm_memory_record record USING (bot, room, record_id)
            JOIN llm_memory_revision revision USING (bot, room, record_id, revision)
            WHERE (subject.bot, subject.room, subject.subject_id) = ($1,$2,$3)
              AND record.kind = 'fact' AND record.state = 'active'
              AND record.expires_at > transaction_timestamp()
              AND NOT EXISTS (
                  SELECT 1 FROM llm_memory_subject peer
                  WHERE (peer.bot, peer.room, peer.record_id) =
                        (subject.bot, subject.room, subject.record_id)
                    AND peer.subject_id <> subject.subject_id
              )
              AND ($4 = '' OR to_tsvector('simple', revision.content) @@ to_tsquery('simple', $4))
            ORDER BY CASE WHEN $4 = '' THEN 0 ELSE
                ts_rank_cd(to_tsvector('simple', revision.content), to_tsquery('simple', $4))
                END DESC, record.ordinal DESC LIMIT 6
            """,
            self.bot,
            room,
            user,
            search,
        )
        return [row["content"] for row in rows]

    async def detail(self, room: str, record: str) -> dict[str, Any]:
        async with (
            self.pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            item = await conn.fetchrow(
                """SELECT record_id, kind, revision, created_at, expires_at FROM llm_memory_record
                   WHERE (bot, room, record_id) = ($1,$2,$3) AND state = 'active'
                     AND expires_at > transaction_timestamp()""",
                self.bot,
                room,
                record,
            )
            if not item:
                raise MemoryError("not_found", "Memory is unavailable")
            revisions = await conn.fetch(
                """SELECT revision, content, reason, created_at FROM llm_memory_revision
                   WHERE (bot, room, record_id) = ($1,$2,$3) ORDER BY revision DESC LIMIT 20""",
                self.bot,
                room,
                record,
            )
            evidence = await conn.fetch(
                """SELECT source_id, quotation FROM llm_memory_evidence
                   WHERE (bot, room, record_id) = ($1,$2,$3) ORDER BY source_id, quotation""",
                self.bot,
                room,
                record,
            )
        return {
            **_timestamps(dict(item)),
            "revisions": [_timestamps(dict(row)) for row in revisions],
            "evidence": [dict(row) for row in evidence],
        }

    async def correct(
        self,
        room: str,
        record: str,
        expected: int,
        content: str,
        reason: str,
        operation: str,
    ) -> dict[str, Any]:
        signature = digest("correct", record, expected, content, reason)
        async with self.pool.acquire() as conn, conn.transaction():
            await self._lock(conn)
            prior = await self._receipt(conn, room, operation, signature)
            if prior is not None:
                return prior
            current = await conn.fetchval(
                """SELECT revision FROM llm_memory_record WHERE (bot, room, record_id) = ($1,$2,$3)
                   AND state = 'active' AND expires_at > transaction_timestamp()""",
                self.bot,
                room,
                record,
            )
            if current is None:
                raise MemoryError("not_found", "Memory is unavailable")
            if current != expected:
                raise MemoryError("conflict", "The memory revision changed")
            revision = current + 1
            await conn.execute(
                "UPDATE llm_memory_record SET revision = $4 WHERE (bot, room, record_id) = ($1,$2,$3)",
                self.bot,
                room,
                record,
                revision,
            )
            await conn.execute(
                """INSERT INTO llm_memory_revision (bot,room,record_id,revision,content,reason)
                   VALUES ($1,$2,$3,$4,$5,$6)""",
                self.bot,
                room,
                record,
                revision,
                content,
                reason,
            )
            result = {"record_id": record, "revision": revision}
            await self._save_receipt(conn, room, operation, signature, result)
            return result

    async def retention(self, room: str) -> dict[str, Any]:
        rows = await self.pool.fetch(
            "SELECT kind, days, revision FROM llm_memory_retention WHERE (bot,room) = ($1,$2)",
            self.bot,
            room,
        )
        policies = {kind: {"days": days, "revision": 0} for kind, days in DEFAULT_DAYS.items()}
        for row in rows:
            policies[row["kind"]] = {"days": row["days"], "revision": row["revision"]}
        return {"policies": policies}

    async def set_retention(
        self, room: str, kind: Kind, expected: int, days: int, operation: str
    ) -> dict[str, Any]:
        signature = digest("retention", kind, expected, days)
        async with self.pool.acquire() as conn, conn.transaction():
            await self._lock(conn)
            prior = await self._receipt(conn, room, operation, signature)
            if prior is not None:
                return prior
            current = (
                await conn.fetchval(
                    "SELECT revision FROM llm_memory_retention WHERE (bot,room,kind) = ($1,$2,$3)",
                    self.bot,
                    room,
                    kind,
                )
                or 0
            )
            if current != expected:
                raise MemoryError("conflict", "The retention policy changed")
            await conn.execute(
                """INSERT INTO llm_memory_retention VALUES ($1,$2,$3,$4,$5)
                   ON CONFLICT (bot,room,kind) DO UPDATE SET revision = EXCLUDED.revision, days = EXCLUDED.days""",
                self.bot,
                room,
                kind,
                current + 1,
                days,
            )
            result = {"kind": kind, "days": days, "revision": current + 1}
            await self._save_receipt(conn, room, operation, signature, result)
            return result

    async def _scrub(
        self, conn: asyncpg.Connection, state: str, rows: Sequence[asyncpg.Record]
    ) -> None:
        keys = [(self.bot, row["room"], row["record_id"]) for row in rows]
        if not keys:
            return
        for table in ("llm_memory_revision", "llm_memory_evidence", "llm_memory_subject"):
            await conn.executemany(
                f"DELETE FROM {table} WHERE (bot,room,record_id) = ($1,$2,$3)", keys
            )
        await conn.executemany(
            "UPDATE llm_memory_record SET state = $4 WHERE (bot,room,record_id) = ($1,$2,$3)",
            [(*key, state) for key in keys],
        )
        await conn.executemany(
            """DELETE FROM llm_memory_operation WHERE (bot,room) = ($1,$2)
               AND result->>'record_id' = $3""",
            keys,
        )

    async def expire(self) -> int:
        async with self.pool.acquire() as conn, conn.transaction():
            await self._lock(conn)
            rows = await conn.fetch(
                """SELECT room, record_id FROM llm_memory_record WHERE bot = $1 AND state = 'active'
                   AND expires_at <= transaction_timestamp() ORDER BY expires_at LIMIT 100""",
                self.bot,
            )
            await self._scrub(conn, "expired", rows)
            return len(rows)

    async def expire_record(
        self, room: str, record: str, expected: int, operation: str
    ) -> dict[str, Any]:
        signature = digest("expire", record, expected)
        async with self.pool.acquire() as conn, conn.transaction():
            await self._lock(conn)
            prior = await self._receipt(conn, room, operation, signature)
            if prior is not None:
                return prior
            item = await conn.fetchrow(
                """SELECT room, record_id, revision FROM llm_memory_record
                   WHERE (bot,room,record_id) = ($1,$2,$3) AND state = 'active'
                     AND expires_at > transaction_timestamp()""",
                self.bot,
                room,
                record,
            )
            if item is None:
                raise MemoryError("not_found", "Memory is unavailable")
            if item["revision"] != expected:
                raise MemoryError("conflict", "The memory revision changed")
            await self._scrub(conn, "expired", [item])
            result = {"record_id": record, "state": "expired"}
            await self._save_receipt(conn, room, operation, signature, result)
            return result

    async def erase(self, operation: str, subject: str) -> None:
        signature = digest("erase", subject)
        async with self.pool.acquire() as conn, conn.transaction():
            await self._lock(conn)
            if await self._receipt(conn, "", operation, signature) is not None:
                return
            await conn.execute(
                """INSERT INTO llm_memory_epoch VALUES ($1,$2,1)
                   ON CONFLICT (bot,subject_id) DO UPDATE SET epoch = llm_memory_epoch.epoch + 1""",
                self.bot,
                subject,
            )
            rows = await conn.fetch(
                "SELECT room, record_id FROM llm_memory_subject WHERE bot = $1 AND subject_id = $2",
                self.bot,
                subject,
            )
            await self._scrub(conn, "erased", rows)
            await self._save_receipt(conn, "", operation, signature, {"erased": len(rows)})


def _timestamps(row: dict[str, Any]) -> dict[str, Any]:
    for key in ("created_at", "expires_at"):
        if key in row:
            row[key] = row[key].isoformat()
    if "ordinal" in row:
        row["ordinal"] = str(row["ordinal"])
    return row
