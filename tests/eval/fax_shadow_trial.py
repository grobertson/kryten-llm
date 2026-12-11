"""Trace one expressly enrolled CyTube test turn through a dry-run Kryten stack."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
from kryten import ChatMessageEvent, KrytenClient
from kryten_llm.components.facet_runtime import (
    FacetRuntime,
    ReplyAttempt,
    ShadowRoute,
    TrustedSource,
)
from kryten_llm.components.llm_manager import LLMManager
from kryten_llm.components.memory.bot_memory import BotMemory, SourceEvidence
from kryten_llm.components.memory.grounded_extractor import (
    CandidateTrace,
    GroundedFactExtractor,
)
from kryten_llm.config import load_config
from kryten_llm.models.config import ExtractorConfig
from kryten_llm.models.phase3 import LLMRequest
from kryten_llm.service import LLMService
from kryten_personality.journal import Journal, ScoringLease
from kryten_personality.reply import read_reply
from kryten_personality.user_relationships import AxisSignal, Score
from kryten_personality.worker import JournalWorker, Route
from pydantic import BaseModel, ConfigDict, Field

BOT = "channel-z-pilot"
ROOM = "channel-z"
DOMAIN = "cytu.be"
TARGET = "FaxHeadroom"
SUBJECT = "ChannelZ"
IN_STREAM = "FAX_SHADOW_INPUT"
OUT_STREAM = "FAX_SHADOW_CHANGES"
CONSUMER = "fax-shadow"
PREFIX = "kryten.pilot.shadow"
QUOTE = "I collect restored 16 mm trailers."
FACT = "ChannelZ collects restored 16 mm trailers."
DISCOVERY = "huihui-lfm2-24b-a2b-abliterated-i1"


class FacetProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    key: str
    delta: float = Field(ge=-0.2, le=0.2)


class Assessment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    facets: list[FacetProposal] = Field(max_length=8)
    warmth: float = Field(ge=-0.25, le=0.25)
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=1, max_length=240)


def stimulus(nonce: str, appreciation: bool = False) -> str:
    if appreciation:
        return (
            f"{TARGET}, pilot slate {nonce}. Thanks for your help sorting those trailers. "
            "You made my night. What should I do next?"
        )
    return (
        f"{TARGET}, pilot slate {nonce}. {QUOTE} "
        "I'm excited to sort them. What is one way to organize the collection?"
    )


def matches(
    event: ChatMessageEvent, lower: datetime, nonce: str, appreciation: bool
) -> bool:
    return (
        event.domain == DOMAIN
        and event.channel == ROOM
        and event.username == SUBJECT
        and not event.shadow
        and event.message == stimulus(nonce, appreciation)
        and lower <= event.timestamp <= lower + timedelta(minutes=6)
    )


def enroll(
    event: ChatMessageEvent, lower: datetime, nonce: str, appreciation: bool
) -> TrustedSource | None:
    if event.rank <= 0 or not matches(event, lower, nonce, appreciation):
        return None
    # The unpredictable, single-use slate identifies our own test even if the
    # bridge redelivers it with a new envelope ID after a reconnect.
    # Epoch zero deliberately cannot re-admit this trial after an erasure.
    return TrustedSource(f"fax-shadow:{nonce}", "live_envelope", "1", event.username, 0)


async def provision(client: KrytenClient) -> None:
    for stream, subjects in (
        (IN_STREAM, [f"{PREFIX}.observations", f"{PREFIX}.replies"]),
        (OUT_STREAM, [f"{PREFIX}.changes"]),
    ):
        spec = {
            "name": stream,
            "subjects": subjects,
            "max_age": 1_800_000_000_000,
            "max_msgs": 128,
            "max_bytes": 1_048_576,
        }
        result = await client.nats_request(f"$JS.API.STREAM.CREATE.{stream}", spec)
        if result.get("error"):
            raise RuntimeError("Trial stream could not be provisioned")
    config = {
        "durable_name": CONSUMER,
        "ack_policy": "explicit",
        "ack_wait": 5_000_000_000,
    }
    result = await client.nats_request(
        f"$JS.API.CONSUMER.DURABLE.CREATE.{IN_STREAM}.{CONSUMER}",
        {"stream_name": IN_STREAM, "config": config},
    )
    if result.get("error"):
        raise RuntimeError("Trial consumer could not be provisioned")


class TrialRuntime(FacetRuntime):
    attempt_id: str | None = None

    def record_reply(self, reply: ReplyAttempt) -> None:
        super().record_reply(reply)
        self.attempt_id = reply.attempt_id


async def shadow(
    config_path: Path,
    nonce: str,
    resume: bool,
    approve_fixture: bool,
    appreciation: bool,
) -> None:
    config = load_config(config_path)
    if (
        config.personality.character_name != TARGET
        or not config.testing.dry_run
        or config.testing.send_to_chat
        or config.testing.log_responses
    ):
        raise ValueError(
            "This trial requires the isolated FaxHeadroom dry-run configuration"
        )
    if [(item.domain, item.channel) for item in config.channels] != [(DOMAIN, ROOM)]:
        raise ValueError("Unexpected channel binding")
    dsn = os.environ["KRYTEN_PERSONALITY_DB_DSN"]
    if (
        config.nats.servers != ["nats://pilot-nats:4222"]
        or urlsplit(dsn).hostname != "pilot-db"
    ):
        raise ValueError(
            "The controlled trial requires the isolated pilot bus and database"
        )
    provider = config.llm_providers[config.default_provider]
    discovery = LLMManager.for_extractor(
        {
            "observer": provider.model_copy(
                update={
                    "model": DISCOVERY,
                    "temperature": 0.1,
                    "max_tokens": 1200,
                }
            )
        }
    )
    verifier = LLMManager.for_extractor(
        {
            "verifier": provider.model_copy(
                update={"temperature": 0.1, "max_tokens": 1200}
            )
        }
    )
    extractor = GroundedFactExtractor(
        discovery, ExtractorConfig(type="llm"), verifier=verifier
    )
    nats = {
        "nats": config.nats.model_dump(),
        "channels": [item.model_dump() for item in config.channels],
    }
    lower = datetime.now(timezone.utc) - timedelta(seconds=2)
    joined = asyncio.Event()
    received: ChatMessageEvent | None = None
    reason = ""

    async with (
        asyncpg.create_pool(
            os.environ["KRYTEN_PERSONALITY_DB_DSN"], min_size=1, max_size=4
        ) as pool,
        KrytenClient(nats) as client,
    ):
        await provision(client)
        consumer = await client.bind_jetstream_consumer(IN_STREAM, CONSUMER)
        route = Route(BOT, ROOM)
        publisher = TrialRuntime(
            ShadowRoute(
                BOT,
                ROOM,
                DOMAIN,
                ROOM,
                IN_STREAM,
                f"{PREFIX}.observations",
                f"{PREFIX}.replies",
            ),
            client,
            lambda event: enroll(event, lower, nonce, appreciation),
            capacity=8,
        )
        worker = JournalWorker(
            Journal(pool, input_stream=IN_STREAM),
            client,
            routes={f"{PREFIX}.observations": route},
            reply_routes={f"{PREFIX}.replies": route},
            notifications={BOT: f"{PREFIX}.changes"},
            output_stream=OUT_STREAM,
            score_timeout=20,
        )
        service = LLMService(config, facet_runtime=publisher)

        async def accept(event: ChatMessageEvent) -> None:
            nonlocal received
            if (
                received is not None
                or not isinstance(event, ChatMessageEvent)
                or not matches(event, lower, nonce, appreciation)
            ):
                return
            if event.rank <= 0:
                # Some CyTube chat envelopes omit rank. Verify this exact test account
                # against the Robot's registered user state while the sender is present.
                account = await client.get_user(ROOM, SUBJECT, domain=DOMAIN)
                rank = account.get("rank") if account else None
                if (
                    account is None
                    or account.get("name") != SUBJECT
                    or type(rank) is not int
                    or rank <= 0
                ):
                    print(
                        "The enrolled message lacked a verified account rank.",
                        flush=True,
                    )
                    return
                event = event.model_copy(update={"rank": rank})
            if received is None:
                received = event
                joined.set()

        client.on("chatmsg")(accept)

        async def score(lease: ScoringLease) -> Score:
            nonlocal reason
            if (
                lease.source_message_id != f"fax-shadow:{nonce}"
                or lease.user_id != SUBJECT
            ):
                raise ValueError("Scoring lease is outside the enrolled trial")
            facets = [
                {
                    key: item.get(key)
                    for key in (
                        "key",
                        "name",
                        "description",
                        "lowCondition",
                        "highCondition",
                    )
                }
                for item in lease.resolved["facets"]
            ]
            response = await discovery.generate_response(
                LLMRequest(
                    system_prompt=(
                        "The only chat shown is a message from the human speaker to the bot. "
                        "Estimate a plausible effect on the bot's state. Never describe an observed "
                        "bot action or reply. Use only the listed facet keys. "
                        "Propose only evidence-based shifts in [-0.2, 0.2] from the prior state, "
                        "omitting facets with no clear signal. Warmth is change in the bot's "
                        "relationship with the speaker. Direct appreciation can support a small increase; "
                        "use zero when the message has no relationship signal. Give a brief reason."
                    ),
                    user_prompt=json.dumps(
                        {
                            "message": stimulus(nonce, appreciation),
                            "facets": facets,
                            "previous": lease.previous,
                        }
                    ),
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": "shadow_assessment",
                            "schema": Assessment.model_json_schema(),
                        },
                    },
                )
            )
            if response is None:
                raise ValueError("Observer response was absent")
            content = response.content.strip()
            try:
                if not content.startswith("{"):
                    content = content[content.index("{") : content.rindex("}") + 1]
                result = Assessment.model_validate_json(content)
                active = set(lease.resolved["activeFacetKeys"])
                changes = {item.key: item.delta for item in result.facets}
                if changes.keys() - active or len(changes) != len(result.facets):
                    raise ValueError("unavailable or duplicate facet")
            except ValueError as exc:
                print(
                    f"Observer structured response rejected ({type(exc).__name__}).",
                    flush=True,
                )
                raise
            reason = result.reason
            return Score(
                changes, {"warmth": AxisSignal(result.warmth, result.confidence)}
            )

        source = f"fax-shadow:{nonce}"
        committed_turn = None
        if resume:
            # Re-score the journal's known terminal failure in place. The Robot
            # envelope, accepted observation and reply disposition remain fixed.
            saved = await pool.fetchrow(
                """
                SELECT o.observation_id, o.source_time, o.status, o.sequence, p.reply_attempt_id
                FROM personality_observation o
                JOIN personality_reply p USING (bot_id, observation_id)
                WHERE o.bot_id = $1 AND o.room_id = $2 AND o.user_id = $3
                    AND o.source_message_id = $4 AND o.input_stream = $5
                    AND o.status IN ('failed', 'applied')
                """,
                BOT,
                ROOM,
                SUBJECT,
                source,
                IN_STREAM,
            )
            if saved is None:
                raise RuntimeError("No recorded trial to resume")
            committed_turn = saved["sequence"]
            if saved["status"] == "failed":
                updated = await pool.execute(
                    """
                    UPDATE personality_observation
                    SET status = 'pending', lease_token = NULL, lease_until = NULL,
                        expires_at = clock_timestamp() + interval '3 minutes'
                    WHERE observation_id = $1 AND bot_id = $2 AND status = 'failed'
                        AND sequence IS NULL
                    """,
                    saved["observation_id"],
                    BOT,
                )
                if updated != "UPDATE 1":
                    raise RuntimeError("The trial is already being retried")
            source_time = saved["source_time"]
            attempt_id = saved["reply_attempt_id"]
        else:
            print("FAX_TRIAL_READY", flush=True)
            await asyncio.wait_for(joined.wait(), timeout=160)
            assert received is not None
            publisher.start()
            try:
                await service._handle_chat_message(received)
            finally:
                await publisher.stop()
            if publisher.counters.persisted != 2 or publisher.attempt_id is None:
                raise RuntimeError("Expected one observation and one reply receipt")
            source_time = received.timestamp
            attempt_id = publisher.attempt_id

        if committed_turn is None:
            for _ in range(30):
                if not await worker.ingest_next(consumer, timeout=0.4):
                    break
            transition = await worker.process_next(BOT, score)
            if transition is None or transition.status != "applied":
                raise RuntimeError("The Observer proposal did not commit")
            committed_turn = transition.sequence
        while await worker.publish_next():
            pass
        receipt = await read_reply(pool, BOT, ROOM, attempt_id)
        if (
            receipt is None
            or not receipt["related_transition"]
            or [part["status"] for part in receipt["parts"]] != ["dry_run"]
        ):
            raise RuntimeError(
                "The dry-run reply did not link to the committed transition"
            )

        if appreciation:
            print(
                json.dumps(
                    {
                        "attempt_id": attempt_id,
                        "committed_turn": committed_turn,
                        "observer_reason": reason,
                    }
                ),
                flush=True,
            )
            return

        trace: list[CandidateTrace] = []
        fact = await extractor.analyze(
            [
                {
                    "username": SUBJECT,
                    "message": stimulus(nonce, appreciation),
                    "message_id": source,
                    "time": source_time.isoformat(),
                }
            ],
            focus_ids={source},
            trace=trace,
        )
        # Synthetic fixture approval covers this exact claim and supporting
        # sentence. Arbitrary extractions remain unadmitted in the trial.
        approved = next(
            (
                item
                for item in fact.facts
                if item.target_user == SUBJECT
                and item.confidence >= 0.6
                and item.evidence.get("message_id") == source
                and QUOTE[2:-1].casefold() in item.evidence.get("quote", "").casefold()
                and "restored" in item.summary.casefold()
                and re.search(r"\b16\s*mm\b", item.summary, re.IGNORECASE)
                and "trailer" in item.summary.casefold()
            ),
            None,
        )
        admitted = False
        recall_match = False
        if approved is not None or approve_fixture:
            memory = BotMemory(pool, BOT)
            record_id = f"fax-trial-{nonce}"
            admitted = await memory.admit(
                ROOM,
                record_id,
                "fact",
                FACT,
                [SourceEvidence(source, stimulus(nonce, appreciation), QUOTE)],
                {SUBJECT: 0},
            )
            try:
                detail = await memory.detail(ROOM, record_id)
            except ValueError:
                detail = None
            if detail is not None:
                recall = await verifier.generate_response(
                    LLMRequest(
                        system_prompt=service.prompt_builder.build_system_prompt(),
                        user_prompt=service.prompt_builder.build_user_prompt(
                            SUBJECT,
                            "What kind of movie material do I collect?",
                            context={"user_memory": detail["revisions"][0]["content"]},
                            trigger_result={
                                "trigger_type": "mention",
                                "trigger_name": TARGET.casefold(),
                            },
                        ),
                    )
                )
                recall_match = (
                    recall is not None
                    and "trailer" in recall.content.casefold()
                    and bool(re.search(r"\b16\s*mm\b", recall.content, re.IGNORECASE))
                )
        contrast = await extractor.analyze(
            [
                {
                    "username": SUBJECT,
                    "message_id": "contrast-fixture",
                    "message": 'The character declares: "I collect 35 mm reels." That\'s my made-up alternate movie dialogue.',
                },
            ]
        )
        print(
            json.dumps(
                {
                    "attempt_id": attempt_id,
                    "committed_turn": committed_turn,
                    "observer_reason": reason,
                    "approved_fact_admitted": admitted,
                    "extractor_matched_fixture": approved is not None,
                    "analysis": [
                        {
                            "outcome": item.outcome,
                            "review": item.review,
                            "citation_issue": item.citation_issue,
                        }
                        for item in trace
                    ],
                    "fictional_dialogue_facts": len(contrast.facts),
                    "fictional_dialogue_drafts": len(contrast.pending),
                    "recalled_fixture": recall_match,
                    "drafts": len(fact.pending),
                }
            ),
            flush=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nonce")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--appreciation", action="store_true", help="Run the relationship-only stimulus"
    )
    parser.add_argument(
        "--approve-fixture",
        action="store_true",
        help="Approve the known synthetic fact from a recorded test turn",
    )
    args = parser.parse_args()
    if re.fullmatch("[a-f0-9]{12}", args.nonce) is None:
        parser.error("The trial requires a fresh twelve-character hexadecimal slate")
    logging.basicConfig(level=logging.INFO)
    if args.approve_fixture and (not args.resume or args.appreciation):
        parser.error("Fixture approval requires a previously recorded test turn")
    asyncio.run(
        shadow(
            args.config,
            args.nonce,
            args.resume,
            args.approve_fixture,
            args.appreciation,
        )
    )


if __name__ == "__main__":
    main()
