"""Synthetic observations run alongside the ordinary Kryten-LLM chat handler."""

import asyncio
import json
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

from kryten import ChatMessageEvent

from kryten_llm.components.facet_guidance import ReplyContextCache
from kryten_llm.components.facet_runtime import FacetRuntime, ShadowRoute, TrustedSource
from kryten_llm.models.config import LLMConfig
from kryten_llm.models.facet_evidence import ReplyEvidenceV1
from kryten_llm.models.phase3 import LLMResponse
from kryten_llm.service import LLMService

ROUTE = ShadowRoute(
    "primary", "fixture", "cytu.be", "testroom", "SYNTHETIC",
    "synthetic.observation", "synthetic.reply",
)
NOW = datetime.now(timezone.utc)


def event(order: int, text: str, user: str = "SyntheticAda", **extra) -> ChatMessageEvent:
    return ChatMessageEvent(
        **{"username": user, "message": text, "timestamp": NOW, "rank": 1,
           "channel": ROUTE.channel, "domain": ROUTE.domain, "correlation_id": str(order), **extra}
    )


def identify(message: ChatMessageEvent) -> TrustedSource | None:
    if message.username not in {"SyntheticAda", "SyntheticBo"}:
        return None
    return TrustedSource(
        source_id=f"source-{message.correlation_id}", quality="live_envelope",
        order=message.correlation_id, user_id=f"account-{message.username}", epoch=0,
    )


def make_service(settings: dict, runtime: FacetRuntime | None = None) -> LLMService:
    service = LLMService(LLMConfig.model_validate(settings), facet_runtime=runtime)
    service.start_time = time.time() - 20
    service._context_pipeline = Mock(
        build=AsyncMock(return_value={}), observe=AsyncMock(),
    )
    service.response_logger.log_response = AsyncMock()
    service.llm_manager.generate_response = AsyncMock(return_value=LLMResponse(
        content="The synthetic weather report is ready.", model_used="fixture", provider_used="test",
    ))
    service.client.send_chat = AsyncMock(side_effect=[
        "synthetic-transport-1", TimeoutError("uncertain publish")
    ])
    return service


async def test_shadow_preserves_legacy_prompts_and_partial_dispatch(minimal_config_dict) -> None:
    settings = {
        **minimal_config_dict,
        "personality": {"character_name": "FixtureBot", "name_variations": ["fixturebot"]},
        "self_service": {"enabled": True},
    }
    publisher = Mock(publish_jetstream=AsyncMock())
    runtime = FacetRuntime(ROUTE, publisher, identify)
    baseline, shadow = make_service(settings), make_service(settings, runtime)
    for service in (baseline, shadow):
        service.response_formatter.format_response = Mock(return_value=["First", "Second", "Third"])
        service.config.message_processing.split_delay_seconds = 0
    messages = [
        event(1, "FixtureBot, can you read the weather report?"),
        event(2, "FixtureBot, can you read the weather report?"),
        event(3, "FixtureBot, please forget me."),
        event(4, "FixtureBot, do you hear me?", shadow=True),
        event(5, "!fixture check"),
        event(6, "An unresolved speaker", user="Unknown"),
        event(7, "An anonymous speaker", rank=0),
    ]
    runtime.start()
    for message in messages:
        await baseline._handle_chat_message(message)
        await shadow._handle_chat_message(message)
    await runtime.stop()
    baseline.llm_manager.generate_response.assert_awaited_once()
    assert baseline.llm_manager.generate_response.await_args_list == shadow.llm_manager.generate_response.await_args_list
    assert baseline._context_pipeline.observe.await_args_list == shadow._context_pipeline.observe.await_args_list
    assert baseline.client.send_chat.await_args_list == shadow.client.send_chat.await_args_list
    records = [(call.args[0], json.loads(call.args[1])) for call in publisher.publish_jetstream.await_args_list]
    assert [row["source_message_id"] for topic, row in records if topic == ROUTE.observations] == [
        "source-1", "source-2",
    ]
    reply = next(row for topic, row in records if topic == ROUTE.replies)
    evidence = ReplyEvidenceV1.model_validate_json(json.dumps(reply))
    assert evidence.source_message_id == "source-1"
    assert evidence.generation.profile_revision == "legacy"
    assert [part.status for part in evidence.parts] == ["dispatched", "unknown"]


async def test_long_multiuser_replay_preserves_exact_source_keys() -> None:
    publisher = Mock(publish_jetstream=AsyncMock())
    runtime = FacetRuntime(ROUTE, publisher, identify)
    runtime.start()
    sources = [
        event(index, f"Fixture workshop note {index}", "SyntheticAda" if index % 2 else "SyntheticBo")
        for index in range(180)
    ]
    for message in [*sources, sources[77]]:
        assert runtime.observe(message, None)
    await runtime.stop()
    keys = [call.kwargs["message_id"] for call in publisher.publish_jetstream.await_args_list]
    assert len(set(keys)) == 180 and keys[-1] == keys[77]
    payloads = [json.loads(call.args[1]) for call in publisher.publish_jetstream.await_args_list]
    assert {row["user_id"] for row in payloads} == {"account-SyntheticAda", "account-SyntheticBo"}
    assert all("message" not in payload for payload in payloads)
    assert runtime.counters.persisted == 181


async def test_full_queue_and_uncertain_receipts_preserve_retry_identity() -> None:
    publisher = Mock(publish_jetstream=AsyncMock(side_effect=[TimeoutError(), object()]))
    runtime = FacetRuntime(ROUTE, publisher, identify, capacity=1)
    assert runtime.observe(event(1, "Queued fixture"), None)
    assert runtime.observe(event(2, "Full fixture"), None) is None
    assert runtime.counters.overflow == 1
    runtime.start()
    await runtime.stop()
    assert publisher.publish_jetstream.await_args_list[0] == publisher.publish_jetstream.await_args_list[1]
    assert runtime.counters.persisted == 1


async def test_reply_guidance_is_pinned_and_can_be_disabled_without_changing_legacy_prompt(
    minimal_config_dict,
) -> None:
    now = 0.0
    revision = "4"
    loaded = asyncio.Event()

    async def load(bot, room, user, epoch):
        loaded.set()
        return {
            "bot_id": bot, "room_id": room, "user_id": user, "epoch": epoch,
            "generation": {
                "profile_revision": revision, "room_sequence": "17",
                "relationship_revision": "16", "memory_policy_revision": "legacy",
            },
            "tone": "warm", "pacing": "measured", "familiarity": "neutral",
        }

    cache = ReplyContextCache(load, clock=lambda: now)
    publisher = Mock(publish_jetstream=AsyncMock())
    runtime = FacetRuntime(ROUTE, publisher, identify, cache=cache, apply_guidance=True)
    runtime.start()
    source = runtime.observe(event(1, "Synthetic warmup"), None)
    assert source and runtime.begin_reply(source).generation.profile_revision == "legacy"
    assert not loaded.is_set(), "A cold reply pin never performs inline I/O"
    await asyncio.wait_for(loaded.wait(), timeout=1)
    for _ in range(30):
        if runtime.begin_reply(source).generation.profile_revision == "4":
            break
        await asyncio.sleep(0.005)
    else:
        raise AssertionError("The synthetic cache did not warm")

    settings = {**minimal_config_dict, "personality": {
        "character_name": "FixtureBot", "name_variations": ["fixturebot"],
    }}
    guided = make_service(settings, runtime)
    guided.response_formatter.format_response = Mock(return_value=["Part one", "Part two"])
    guided.config.message_processing.split_delay_seconds = 0

    async def send(_channel, _part, **_kwargs):
        nonlocal revision
        revision = "5"
        cache.invalidate(ROUTE.bot_id, ROUTE.room_id)
        return "fixture-request"

    guided.client.send_chat = AsyncMock(side_effect=send)
    await guided._handle_chat_message(event(2, "FixtureBot, read the synthetic report."))
    request = guided.llm_manager.generate_response.await_args.args[0]
    assert "Use a slightly warmer tone." in request.system_prompt
    assert "Use a measured conversational pace." in request.system_prompt
    assert runtime.begin_reply(source).generation.profile_revision == "legacy"

    runtime.apply_guidance = False
    baseline, disabled = make_service(settings), make_service(settings, runtime)
    trigger = event(3, "FixtureBot, another synthetic report?")
    await baseline._handle_chat_message(trigger)
    await disabled._handle_chat_message(trigger)
    assert baseline.llm_manager.generate_response.await_args == disabled.llm_manager.generate_response.await_args
    now = 10
    assert runtime.begin_reply(source).generation.profile_revision == "legacy"
    await runtime.stop()
    replies = [
        json.loads(call.args[1]) for call in publisher.publish_jetstream.await_args_list
        if call.args[0] == ROUTE.replies
    ]
    assert [reply["generation"]["profile_revision"] for reply in replies] == ["4", "legacy"]
    assert [part["status"] for part in replies[0]["parts"]] == ["dispatched", "dispatched"]
