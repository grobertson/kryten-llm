"""Bounded background context loading and immutable reply pins."""

from __future__ import annotations

import asyncio
import hmac
import json
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from hashlib import sha256
from typing import Any, Literal, Protocol

from pydantic import Field, NonNegativeInt

from kryten_llm.models.facet_evidence import (
    GenerationContextV1,
    Identifier,
    ObservationEvidence,
    WireModel,
)

Key = tuple[str, str, str, int]
ContextLoader = Callable[[str, str, str, int], Awaitable[Mapping[str, object] | None]]

DIRECTIVES = {
    "warm": "Use a slightly warmer tone.",
    "reserved": "Use a slightly more reserved tone.",
    "relaxed": "Use a relaxed conversational pace.",
    "measured": "Use a measured conversational pace.",
    "familiar": "Use an easy conversational register.",
    "formal": "Use a slightly more formal register.",
}


class ContextTransport(Protocol):
    async def nats_request(
        self, subject: str, payload: dict[str, Any], *, timeout: float
    ) -> dict[str, Any]: ...


class NatsReplyContextLoader:
    def __init__(self, transport: ContextTransport, subject: str, secret: str) -> None:
        if not subject or len(secret) < 32:
            raise ValueError("A private context subject and dedicated secret are required")
        self._transport, self._subject, self._secret = transport, subject, secret.encode()

    async def __call__(
        self, bot: str, room: str, user: str, epoch: int
    ) -> Mapping[str, object] | None:
        payload: dict[str, Any] = {
            "service": "personality",
            "command": "reply.context",
            "issued_at": int(time.time()),
            "bot_id": bot,
            "room_id": room,
            "user_id": user,
            "admission_epoch": epoch,
        }
        content = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        payload["signature"] = hmac.new(self._secret, content.encode(), sha256).hexdigest()
        result = await self._transport.nats_request(self._subject, payload, timeout=0.8)
        if result.get("service") != "personality" or result.get("command") != "reply.context":
            return None
        data = result.get("data")
        return data if result.get("success") is True and isinstance(data, dict) else None


class ReplyGuidance(WireModel):
    bot_id: Identifier
    room_id: Identifier
    user_id: Identifier
    epoch: NonNegativeInt
    generation: GenerationContextV1
    persona: str = Field(default="", max_length=16384)
    facet_cues: list[str] = Field(default_factory=list, max_length=6)
    tone: Literal["neutral", "warm", "reserved"]
    pacing: Literal["neutral", "relaxed", "measured"]
    familiarity: Literal["neutral", "familiar", "formal"]

    @property
    def key(self) -> Key:
        return self.bot_id, self.room_id, self.user_id, self.epoch

    def instructions(self) -> str:
        lines = [
            DIRECTIVES[signal]
            for signal in (self.tone, self.pacing, self.familiarity)
            if signal != "neutral"
        ]
        cues = [*lines, *self.facet_cues]
        if not cues:
            return ""
        return "\n".join(
            [
                *cues,
                "The active persona rules and the current speaker's request take precedence "
                "over these carried-over cues. Use this guidance as subtext without reporting it.",
            ]
        )


class ReplyContextCache:
    def __init__(
        self,
        load: ContextLoader,
        *,
        capacity: int = 128,
        ttl: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if capacity < 1 or not 0 < ttl <= 10:
            raise ValueError("Reply cache needs a positive capacity and a short TTL")
        self._load = load
        self._capacity = capacity
        self._ttl = ttl
        self._clock = clock
        self._values: OrderedDict[Key, tuple[float, ReplyGuidance | None]] = OrderedDict()
        self._fetches: dict[Key, asyncio.Task[None]] = {}
        self.hits = 0
        self.fallbacks = 0

    def pin(self, source: ObservationEvidence) -> ReplyGuidance | None:
        if source.user_id is None or source.admission_epoch is None:
            return None
        key = (source.bot_id, source.room_id, source.user_id, source.admission_epoch)
        entry = self._values.get(key)
        now = self._clock()
        if entry is None or entry[0] - now <= self._ttl / 2:
            if key not in self._fetches and len(self._fetches) < 4:
                self._fetches[key] = asyncio.create_task(self._refresh(key))
        if entry is not None and entry[0] > now and entry[1] is not None:
            self._values.move_to_end(key)
            self.hits += 1
            return entry[1]
        self.fallbacks += 1
        return None

    async def _refresh(self, key: Key) -> None:
        task = asyncio.current_task()
        try:
            result = await asyncio.wait_for(self._load(*key), timeout=1)
            guidance = ReplyGuidance.model_validate(result) if result is not None else None
            if guidance is not None and guidance.key != key:
                return
            if self._fetches.get(key) is task:
                self._values[key] = (self._clock() + self._ttl, guidance)
                self._values.move_to_end(key)
                if len(self._values) > self._capacity:
                    self._values.popitem(last=False)
        except Exception:
            # Reply generation will use its legacy context while unavailable.
            pass
        finally:
            if self._fetches.get(key) is task:
                self._fetches.pop(key, None)

    def invalidate(self, bot: str, room: str, user: str | None = None) -> None:
        for key in self._values.keys() | self._fetches.keys():
            if key[:2] == (bot, room) and (user is None or key[2] == user):
                self._values.pop(key, None)
                task = self._fetches.pop(key, None)
                if task is not None:
                    task.cancel()

    async def close(self) -> None:
        tasks = tuple(self._fetches.values())
        self._fetches.clear()
        self._values.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
