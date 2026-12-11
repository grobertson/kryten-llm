"""Synthetic observation and reply evidence alongside the normal chat path."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Literal, Protocol
from uuid import uuid4

from kryten import ChatMessageEvent

from kryten_llm.components.facet_guidance import ReplyContextCache
from kryten_llm.models.facet_evidence import (
    GenerationContextV1,
    ObservationEvidence,
    ObservationEvidenceV1,
    ObservationEvidenceV2,
    ReplyEvidenceV1,
    ReplyPartV1,
    SubjectEpoch,
    observation_id,
)

logger = logging.getLogger(__name__)
LEGACY_CONTEXT = GenerationContextV1(
    profile_revision="legacy",
    room_sequence="0",
    relationship_revision=None,
    memory_policy_revision="legacy",
)


@dataclass(frozen=True)
class TrustedSource:
    source_id: str
    quality: Literal["live_envelope", "verified_replay"]
    order: str
    user_id: str
    epoch: int
    related_subjects: tuple[SubjectEpoch, ...] = ()


@dataclass(frozen=True)
class ShadowRoute:
    bot_id: str
    room_id: str
    domain: str
    channel: str
    stream: str
    observations: str
    replies: str


class DurablePublisher(Protocol):
    async def publish_jetstream(
        self, subject: str, data: str, *, stream: str, message_id: str, timeout: float
    ) -> object: ...


@dataclass
class ReplyAttempt:
    observation: ObservationEvidence
    generation: GenerationContextV1
    instructions: str = ""
    persona: str = ""
    attempt_id: str = field(default_factory=lambda: uuid4().hex)
    parts: list[ReplyPartV1] = field(default_factory=list)

    def record(
        self,
        status: Literal["dispatched", "unknown", "failed", "dry_run"],
        request_id: str | None = None,
    ) -> None:
        self.parts.append(
            ReplyPartV1(
                part_index=len(self.parts),
                status=status,
                dispatch_request_id=request_id,
            )
        )

    def evidence(self) -> ReplyEvidenceV1:
        return ReplyEvidenceV1(
            schema_version=1,
            bot_id=self.observation.bot_id,
            room_id=self.observation.room_id,
            source_message_id=self.observation.source_message_id,
            reply_attempt_id=self.attempt_id,
            trace_id=self.observation.trace_id,
            generation=self.generation,
            parts=tuple(self.parts),
        )


@dataclass
class ShadowCounters:
    persisted: int = 0
    overflow: int = 0
    unacknowledged: int = 0
    invalid_source: int = 0


class FacetRuntime:
    """No I/O on the chat path. The caller supplies the trusted source resolver."""

    def __init__(
        self,
        route: ShadowRoute,
        publisher: DurablePublisher,
        resolve: Callable[[ChatMessageEvent], TrustedSource | None],
        *,
        capacity: int = 256,
        cache: ReplyContextCache | None = None,
        apply_guidance: bool = False,
    ) -> None:
        if capacity < 1 or not all(vars(route).values()) or route.observations == route.replies:
            raise ValueError("A bound route, distinct subjects, and positive capacity are required")
        self._route = route
        self._publisher = publisher
        self._resolve = resolve
        self._cache = cache
        self.apply_guidance = apply_guidance
        self._queue: asyncio.Queue[tuple[str, str, str]] = asyncio.Queue(capacity)
        self._task: asyncio.Task[None] | None = None
        self.counters = ShadowCounters()

    def observe(self, event: ChatMessageEvent, trace_id: str | None) -> ObservationEvidence | None:
        route = self._route
        if (event.domain, event.channel) != (route.domain, route.channel) or event.rank <= 0:
            return None
        try:
            source = self._resolve(event)
            if source is None:
                return None
            fields = dict(
                kind="chat",
                bot_id=route.bot_id,
                room_id=route.room_id,
                source_message_id=source.source_id,
                source_quality=source.quality,
                source_time=event.timestamp,
                ingress_order=source.order,
                trace_id=trace_id or source.source_id,
                user_id=source.user_id,
                admission_epoch=source.epoch,
                admission="admitted",
                observation_id=observation_id(
                    route.bot_id, route.room_id, source.source_id, "chat"
                ),
            )
            observation: ObservationEvidence
            if source.related_subjects:
                observation = ObservationEvidenceV2.model_validate(
                    {
                        **fields,
                        "schema_version": 2,
                        "related_subjects": source.related_subjects,
                    }
                )
            else:
                observation = ObservationEvidenceV1.model_validate({**fields, "schema_version": 1})
        except Exception:
            self.counters.invalid_source += 1
            logger.warning("Facet shadow rejected invalid source evidence")
            return None
        if self._enqueue(
            route.observations, observation.observation_id, observation.model_dump_json()
        ):
            return observation
        return None

    def begin_reply(self, observation: ObservationEvidence) -> ReplyAttempt:
        guidance = self._cache.pin(observation) if self._cache is not None else None
        if self.apply_guidance and guidance is not None:
            return ReplyAttempt(observation, guidance.generation, guidance.instructions())
        return ReplyAttempt(observation, LEGACY_CONTEXT)

    def record_reply(self, reply: ReplyAttempt) -> None:
        evidence = reply.evidence()
        key = sha256(f"facet-reply-v1:{evidence.reply_attempt_id}".encode()).hexdigest()
        self._enqueue(self._route.replies, key, evidence.model_dump_json())

    def _enqueue(self, subject: str, key: str, data: str) -> bool:
        try:
            self._queue.put_nowait((subject, key, data))
        except asyncio.QueueFull:
            self.counters.overflow += 1
            return False
        return True

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._publish_loop())

    async def stop(self) -> None:
        if self._cache is not None:
            await self._cache.close()
        if self._task is None:
            return
        try:
            await asyncio.wait_for(self._queue.join(), timeout=2)
        except asyncio.TimeoutError:
            pass
        finally:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
            while not self._queue.empty():
                self._queue.get_nowait()
                self._queue.task_done()
                self.counters.unacknowledged += 1

    async def _publish_loop(self) -> None:
        while True:
            subject, key, data = await self._queue.get()
            persisted = False
            try:
                for delay in (0.0, 0.05, 0.2):
                    if delay:
                        await asyncio.sleep(delay)
                    try:
                        await asyncio.wait_for(
                            self._publisher.publish_jetstream(
                                subject,
                                data,
                                stream=self._route.stream,
                                message_id=key,
                                timeout=1,
                            ),
                            timeout=1.5,
                        )
                    except Exception:
                        continue
                    persisted = True
                    break
            finally:
                if persisted:
                    self.counters.persisted += 1
                else:
                    self.counters.unacknowledged += 1
                self._queue.task_done()
