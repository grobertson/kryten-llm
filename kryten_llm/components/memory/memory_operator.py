"""Signed, bot- and room-bound NATS memory operator."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import signal
import time
from contextlib import AsyncExitStack
from hashlib import sha256
from typing import Any, cast

import asyncpg
from kryten import KrytenClient

from .bot_memory import DEFAULT_DAYS, MEMORY_ID, BotMemory, Kind, MemoryError, migrate_memory

logger = logging.getLogger(__name__)


def _text(value: object, limit: int) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= limit
        or not value.strip()
        or "\x00" in value
    ):
        raise MemoryError("invalid_request", "Invalid text value")
    return value


def _key(value: object) -> str:
    identifier = _text(value, 128)
    if not MEMORY_ID.fullmatch(identifier):
        raise MemoryError("invalid_request", "Invalid identifier")
    return identifier


def _integer(value: Any, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise MemoryError("invalid_request", "Invalid integer value")
    return value


def _kind(value: Any) -> Kind:
    if not isinstance(value, str) or value not in DEFAULT_DAYS:
        raise MemoryError("invalid_request", "Invalid memory kind")
    return cast(Kind, value)


def _signed(request: dict[str, Any], secret: bytes) -> bool:
    signature, issued = request.get("signature"), request.get("issued_at")
    if (
        not isinstance(signature, str)
        or len(signature) != 64
        or not signature.isascii()
        or type(issued) is not int
        or abs(time.time() - issued) > 60
    ):
        return False
    body = json.dumps(
        {key: value for key, value in request.items() if key != "signature"},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hmac.compare_digest(signature, hmac.new(secret, body.encode(), sha256).hexdigest())


class MemoryCommands:
    def __init__(
        self,
        store: BotMemory,
        rooms: list[str],
        secret: str,
        erase_secret: str,
        *,
        ledger: asyncpg.Pool | None = None,
        sink_id: str | None = None,
    ) -> None:
        if (
            len(secret) < 32
            or len(erase_secret) < 32
            or secret == erase_secret
            or not isinstance(rooms, list)
            or not rooms
        ):
            raise ValueError("Memory needs room bindings and distinct operator and erasure secrets")
        if (ledger is None) != (sink_id is None):
            raise ValueError("The erasure ledger and sink identity must be set together")
        self.store, self.rooms = store, frozenset(_key(room) for room in rooms)
        self.secret, self.erase_secret = secret.encode(), erase_secret.encode()
        self.ledger, self.sink_id = ledger, sink_id

    async def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        command = request.get("command")
        envelope = {"service": "memory", "command": command}
        try:
            if not isinstance(command, str):
                raise MemoryError("invalid_request", "Invalid memory command")
            if request.get("service") != "memory" or request.get("bot_id") != self.store.bot:
                raise MemoryError("not_found", "Memory bot is unavailable")
            if command == "memory.erase.internal":
                if not _signed(request, self.erase_secret):
                    raise MemoryError("forbidden", "A trusted erasure coordinator is required")
                await self.store.erase(
                    _key(request.get("operation_id")), _text(request.get("user_id"), 256)
                )
                data: dict[str, Any] = {}
            else:
                scopes, bots = request.get("scopes"), request.get("allowed_bots")
                if (
                    not _signed(request, self.secret)
                    or not isinstance(bots, list)
                    or self.store.bot not in bots
                ):
                    raise MemoryError("forbidden", "A trusted gateway is required")
                if not isinstance(scopes, list) or "memory_read" not in scopes:
                    raise MemoryError("forbidden", "Memory read access is required")
                room = _key(request.get("room_id"))
                if room not in self.rooms:
                    raise MemoryError("not_found", "Memory room is unavailable")
                if self.ledger is not None and await self.ledger.fetchval(
                    """SELECT EXISTS(SELECT 1 FROM personality_forget_sink
                       WHERE sink_id = $1 AND completed_at IS NULL)""",
                    self.sink_id,
                ):
                    raise MemoryError("unavailable", "Bot memory is waiting for erasure")
                data = await self._operator(command, room, request, scopes)
            return {**envelope, "success": True, "data": data}
        except MemoryError as error:
            return {**envelope, "success": False, "code": error.code, "error": str(error)}
        except (TypeError, ValueError, OverflowError):
            return {
                **envelope,
                "success": False,
                "code": "invalid_request",
                "error": "Invalid memory request",
            }
        except Exception:
            logger.error("Memory operator request could not complete")
            return {**envelope, "success": False, "code": "unavailable"}

    async def _operator(
        self, command: str, room: str, request: dict[str, Any], scopes: list[str]
    ) -> dict[str, Any]:
        if command == "memory.list":
            kind = request.get("kind")
            cursor = request.get("before")
            if cursor is not None and (
                not isinstance(cursor, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", cursor)
            ):
                raise MemoryError("invalid_request", "Invalid memory cursor")
            before = _integer(int(cursor), 1, 2**63 - 1) if cursor is not None else None
            return await self.store.list(room, _kind(kind) if kind is not None else None, before)
        if command == "memory.get":
            detail = await self.store.detail(room, _key(request.get("record_id")))
            if "evidence" not in scopes:
                detail["evidence"] = []
            return detail
        if command == "memory.retention":
            return await self.store.retention(room)
        if "memory_edit" not in scopes:
            raise MemoryError("forbidden", "Memory edit access is required")
        operation = _key(request.get("operation_id"))
        expected = _integer(request.get("expected_revision"), 0, 2**31 - 2)
        if command == "memory.retention.update":
            return await self.store.set_retention(
                room,
                _kind(request.get("kind")),
                expected,
                _integer(request.get("days"), 1, 3650),
                operation,
            )
        record = _key(request.get("record_id"))
        if command == "memory.correct":
            return await self.store.correct(
                room,
                record,
                expected,
                _text(request.get("content"), 5000),
                _text(request.get("reason"), 1000),
                operation,
            )
        if command == "memory.expire":
            return await self.store.expire_record(room, record, expected, operation)
        raise MemoryError("invalid_request", "Unknown memory command")


async def _serve() -> None:
    env = os.environ
    stop = asyncio.Event()
    if os.name != "nt":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    config = {
        "nats": {"servers": [env["KRYTEN_MEMORY_NATS_URL"]]},
        "channels": [
            {"domain": env["KRYTEN_MEMORY_DOMAIN"], "channel": env["KRYTEN_MEMORY_CHANNEL"]}
        ],
    }
    async with (
        asyncpg.create_pool(env["KRYTEN_MEMORY_DB_DSN"], min_size=1, max_size=4) as pool,
        AsyncExitStack() as stack,
    ):
        async with pool.acquire() as conn:
            await migrate_memory(conn)
        store = BotMemory(pool, _key(env["KRYTEN_MEMORY_BOT"]))
        ledger = None
        ledger_dsn = env.get("KRYTEN_MEMORY_ERASURE_LEDGER_DSN")
        if ledger_dsn:
            ledger = await stack.enter_async_context(
                asyncpg.create_pool(ledger_dsn, min_size=1, max_size=2)
            )
        commands = MemoryCommands(
            store,
            json.loads(env["KRYTEN_MEMORY_ROOMS"]),
            env["KRYTEN_MEMORY_COMMAND_SECRET"],
            env["KRYTEN_MEMORY_ERASE_SECRET"],
            ledger=ledger,
            sink_id=env.get("KRYTEN_MEMORY_ERASURE_SINK"),
        )
        async with KrytenClient(config) as client:
            await client.subscribe_request_reply(
                env["KRYTEN_MEMORY_COMMAND_SUBJECT"], commands.handle
            )
            while not stop.is_set():
                try:
                    while await store.expire() == 100:
                        await asyncio.sleep(0)
                except Exception:
                    logger.error("Memory retention will retry")
                try:
                    await asyncio.wait_for(stop.wait(), timeout=30)
                except asyncio.TimeoutError:
                    pass


def main() -> None:
    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        pass
