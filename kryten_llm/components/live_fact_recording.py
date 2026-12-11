"""Bounded live fact recording from verified room messages."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone

from kryten import ChatMessageEvent  # type: ignore[import-untyped]

from kryten_llm.components.llm_manager import LLMManager
from kryten_llm.components.memory.bot_memory import BotMemory, SourceEvidence, digest
from kryten_llm.components.memory.chat_input import is_fact_input_noise
from kryten_llm.components.memory.grounded_extractor import build_grounded_extractor
from kryten_llm.components.memory.safety import is_safe_message
from kryten_llm.models.config import LiveFactRecordingConfig

logger = logging.getLogger(__name__)
_MAX_AGE = timedelta(minutes=2)
_PERSONAL = re.compile(r"\b(?:i|my|me|mine)\b", re.IGNORECASE)
_FICTION = re.compile(
    r"\b(?:alternate (?:movie )?(?:dialogue|lines?)|"
    r"(?:the|my|a) (?:character|villain|narrator) (?:says|said|declares)|"
    r"(?:made.up|fictional|scripted) (?:dialogue|lines?|scene))\b",
    re.IGNORECASE,
)
_TRANSIENT = re.compile(
    r"\b(?:just (?:made|ate|cooked|ordered|bought|watched|had|finished|started)|"
    r"right now|for tonight|just now|at the moment|this evening|this morning)\b",
    re.IGNORECASE,
)
_ENDURING = re.compile(
    r"\b(?:always|usually|often|regularly|every|favou?rite|prefer(?:s|red)?|"
    r"collect(?:s|ed)?|since|for (?:many|several|\d+) years?|"
    r"graduated|degree|used to|no longer|live in|work as)\b",
    re.IGNORECASE,
)


def _durable(source: str, supporting_text: str) -> bool:
    return not _FICTION.search(source) and (
        not _TRANSIENT.search(source) or bool(_ENDURING.search(supporting_text))
    )


class LiveFactRecorder:
    def __init__(
        self,
        settings: LiveFactRecordingConfig,
        memory: BotMemory,
        room: str,
        own_name: str,
        registered: Callable[[ChatMessageEvent], Awaitable[ChatMessageEvent | None]],
        erasure_blocks: Callable[[str, datetime], Awaitable[bool]],
    ) -> None:
        extractor = settings.extractor
        discovery = extractor.llm
        if discovery is None or extractor.grounded.verifier is None:
            raise ValueError("Live fact recording requires discovery and verification providers")
        manager = LLMManager.for_extractor(
            discovery.providers,
            discovery.provider_priority,
            discovery.retry_strategy,
            discovery.round_robin,
        )
        self.extractor = build_grounded_extractor(manager, extractor, logger)
        self.min_confidence = extractor.attribution.min_confidence
        self.memory, self.room = memory, room
        self.excluded = frozenset(
            speaker.casefold() for speaker in (*settings.ignored_speakers, own_name)
        )
        self.registered, self.erasure_blocks = registered, erasure_blocks
        self.started = datetime.now(timezone.utc)
        self.queue: asyncio.Queue[tuple[str, ChatMessageEvent]] = asyncio.Queue(64)
        self.task: asyncio.Task[None] | None = None

    def offer(self, event: ChatMessageEvent, source: str) -> None:
        now = datetime.now(timezone.utc)
        if (
            event.username.casefold() in self.excluded
            or not event.username.strip()
            or event.shadow
            or event.timestamp.utcoffset() is None
            or not self.started <= event.timestamp <= now + timedelta(seconds=2)
            or now - event.timestamp > _MAX_AGE
            or not 8 <= len(event.message) <= 1200
            or not _PERSONAL.search(event.message)
            or is_fact_input_noise(event.message)
            or not _durable(event.message, event.message)
            or not is_safe_message(event.message)
        ):
            return
        try:
            self.queue.put_nowait((source, event))
        except asyncio.QueueFull:
            logger.debug("Live fact queue is full")

    def start(self) -> None:
        if self.task is None:
            self.task = asyncio.create_task(self._run())
            logger.info("Live grounded fact recorder ready")

    async def _run(self) -> None:
        while True:
            batch = [await self.queue.get()]
            while len(batch) < 6 and not self.queue.empty():
                batch.append(self.queue.get_nowait())
            try:
                await asyncio.wait_for(self._record(batch), timeout=55)
            except Exception as exc:
                logger.warning("Live fact batch skipped (%s)", type(exc).__name__)
            finally:
                for _ in batch:
                    self.queue.task_done()

    async def _record(self, batch: list[tuple[str, ChatMessageEvent]]) -> None:
        eligible: dict[str, tuple[ChatMessageEvent, int]] = {}
        for source, event in batch:
            if source in eligible or datetime.now(timezone.utc) - event.timestamp > _MAX_AGE:
                continue
            if await self.registered(event) is None:
                continue
            epoch = await self.memory.epoch(event.username)
            if not await self.erasure_blocks(event.username, event.timestamp):
                eligible[source] = (event, epoch)
        if not eligible:
            return
        result = await self.extractor.analyze(
            [
                {
                    "message_id": source,
                    "username": event.username,
                    "message": event.message,
                    "time": event.timestamp.isoformat(),
                }
                for source, (event, _) in eligible.items()
            ],
            verify_all=True,
        )
        written = 0
        for fact in result.facts:
            message_id = fact.evidence.get("message_id")
            quote = fact.evidence.get("quote")
            if (
                not isinstance(message_id, str)
                or message_id not in eligible
                or not isinstance(quote, str)
                or fact.confidence < self.min_confidence
            ):
                continue
            event, epoch = eligible[message_id]
            if (
                fact.target_user != event.username
                or quote not in event.message
                or not _durable(event.message, quote)
                or datetime.now(timezone.utc) - event.timestamp > _MAX_AGE
                or await self.erasure_blocks(event.username, event.timestamp)
            ):
                continue
            normalized = " ".join(fact.summary.casefold().strip(" .!?").split())
            record = "live-" + digest(event.username, normalized)
            written += await self.memory.admit(
                self.room,
                record,
                "fact",
                f"{event.username}: {fact.summary}",
                [SourceEvidence(message_id, event.message, quote)],
                {event.username: epoch},
            )
        if written:
            logger.info("Recorded %d verified live fact(s)", written)

    async def close(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        while not self.queue.empty():
            self.queue.get_nowait()
            self.queue.task_done()
