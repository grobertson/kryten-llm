from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from kryten import ChatMessageEvent

pytest.importorskip("kryten_personality")

from kryten_llm.components.live_facets import LiveFacets, source_key
from kryten_llm.models.config import LiveFacetsConfig


def config():
    return LiveFacetsConfig(
        bot_id="bot",
        room_id="room",
        allowed_speakers=["PilotTester"],
        input_stream="INPUT",
        change_stream="CHANGES",
        consumer="reader",
        subject_prefix="fixture.private",
        state_dsn_env="STATE_DSN",
        ledger_dsn_env="LEDGER_DSN",
        observer={
            "providers": {
                "test": {
                    "name": "test",
                    "type": "openai_compatible",
                    "base_url": "http://localhost:1234/v1",
                    "model": "fixture",
                    "api_key": "fixture",
                }
            },
        },
        recall_enabled=True,
    )


def event(**fields):
    data = {
        "username": "PilotTester",
        "message": "PilotBot, what do I collect?",
        "timestamp": datetime.now(timezone.utc),
        "rank": 1,
        "correlation_id": "first",
        "channel": "room",
        "domain": "example.test",
    }
    return ChatMessageEvent(**{**data, **fields})


def live():
    client = SimpleNamespace(get_user=AsyncMock(return_value={"name": "PilotTester", "rank": 1}))
    state = SimpleNamespace(fetchval=AsyncMock(return_value=2))
    ledger = SimpleNamespace(fetchval=AsyncMock(return_value=False))
    worker = LiveFacets(config(), "example.test", "room", "PilotBot", client, state, ledger)
    return worker, client, ledger


async def test_bare_checkout_code_requires_explicit_admission_path():
    worker, client, ledger = live()
    code = event(message="A7K2", rank=0)
    assert await worker.observe(code, "ordinary") is None
    client.get_user.assert_not_awaited()
    proof = await worker.observe(code, "checkout", checkout_control=True)
    assert proof is not None and proof.admission == "admitted"
    assert proof.user_id == code.username
    client.get_user.assert_awaited_once()


async def test_bare_checkout_code_still_rejects_unregistered_and_shadow_users():
    worker, client, ledger = live()
    client.get_user.return_value = None
    assert (
        await worker.observe(event(message="A7K2", rank=0), "checkout", checkout_control=True)
        is None
    )
    client.get_user.return_value = {"name": "PilotTester", "rank": 1}
    assert (
        await worker.observe(event(message="A7K2", shadow=True), "checkout", checkout_control=True)
        is None
    )


async def test_enrolled_sender_rank_and_replay_fences():
    worker, client, ledger = live()
    fresh = event(rank=0)
    assert source_key(fresh) == source_key(
        fresh.model_copy(update={"correlation_id": "renumbered"})
    )
    assert source_key(fresh) != source_key(
        fresh.model_copy(update={"timestamp": fresh.timestamp + timedelta(milliseconds=1)})
    )

    assert await worker.observe(event(username="Other"), "trace") is None
    assert (
        await worker.observe(event(message="Someone mentioned AnotherPilotBot."), "trace") is None
    )
    assert await worker.observe(event(shadow=True), "trace") is None
    assert (
        await worker.observe(event(timestamp=worker.started - timedelta(seconds=1)), "trace")
        is None
    )
    client.get_user.assert_not_awaited()

    client.get_user.return_value = None
    assert await worker.observe(fresh, "trace") is None
    client.get_user.return_value = {"name": "PilotTester", "rank": 1}
    proof = await worker.observe(fresh, "trace")
    assert proof is not None and proof.admission_epoch == 2 and proof.user_id == "PilotTester"
    assert (
        await worker.observe(fresh.model_copy(update={"correlation_id": "renumbered"}), "trace")
        is None
    )

    ledger.fetchval.return_value = True
    after = fresh.model_copy(update={"timestamp": fresh.timestamp + timedelta(milliseconds=1)})
    assert await worker.observe(after, "trace") is None


async def test_current_speaker_recall_and_erase_barrier():
    worker, _, ledger = live()
    employee = await worker.observe(event(), "trace")
    assert employee is not None
    recall = AsyncMock(return_value=["Collects restored trailers."])
    worker.memory = SimpleNamespace(recall_personal=recall)
    assert await worker.recall(employee, "How is the screening going?") == ""
    assert "Collects restored trailers." in await worker.recall(
        employee, "Remind me what I said about my trailers?"
    )
    recall.reset_mock()
    assert (
        await worker.recall(
            employee.model_copy(update={"room_id": "elsewhere"}), "What do I collect?"
        )
        == ""
    )
    assert (
        await worker.recall(employee.model_copy(update={"user_id": "Other"}), "What do I collect?")
        == ""
    )
    recall.assert_not_awaited()
    assert "restored trailers" in await worker.recall(employee, "What do I collect?")
    recall.assert_awaited_once_with("room", "PilotTester")
    ledger.fetchval.side_effect = [False, True]
    assert await worker.recall(employee, "What do I collect?") == ""


async def test_named_levels_translate_to_bounded_changes():
    worker, _, _ = live()
    proof = await worker.observe(event(), "trace")
    assert proof is not None
    worker.model = SimpleNamespace(
        generate_response=AsyncMock(
            return_value=SimpleNamespace(
                content=(
                    '{"facets":[{"key":"mental_clarity","change":"moderate increase"}],'
                    '"warmth":"small decrease","confidence":"medium"}'
                )
            ),
        )
    )
    lease = SimpleNamespace(
        source_message_id=proof.source_message_id,
        bot_id=proof.bot_id,
        room_id=proof.room_id,
        user_id=proof.user_id,
        previous={"mental_clarity": 0.3},
        resolved={"facets": [{"key": "mental_clarity"}], "activeFacetKeys": ["mental_clarity"]},
    )
    result = await worker._score(lease)
    assert result.facets == {"mental_clarity": 0.1}
    assert result.axes["warmth"].change == -0.04
    assert result.axes["warmth"].confidence == 0.55
    assert result.axes["familiarity"].change == 0.04
    assert result.axes["familiarity"].confidence == 0.85
    schema = worker.model.generate_response.call_args.args[0].response_format["json_schema"][
        "schema"
    ]
    assert schema["$defs"]["FacetProposal"]["properties"]["key"]["enum"] == ["mental_clarity"]
    assert {"warmth", "ease"} <= set(schema["required"])
    import json

    request = worker.model.generate_response.call_args.args[0]
    assert json.loads(request.system_prompt.split("enforce response_format): ")[1]) == schema
    worker.model.generate_response.return_value.finish_reason = "length"
    with pytest.raises(ValueError, match="truncated"):
        await worker._score_direct(lease)
    worker.model.generate_response.return_value.finish_reason = "stop"
    worker.model.generate_response.return_value.content = (
        '{"facets":[{"key":"mental_clarity","change":"small increase"},'
        '{"key":"mental_clarity","change":"moderate increase"}],'
        '"warmth":"unchanged","confidence":"high"}'
    )
    repeated = await worker._score(lease)
    assert repeated.facets == {"mental_clarity": 0.1}


async def test_registered_room_users_receive_scoped_guidance_and_callbacks():
    from unittest.mock import patch

    worker, client, ledger = live()
    worker.options.all_registered_speakers = True
    worker.options.contextual_recall = True
    worker.excluded = frozenset(["faxybrown", "vhsoracle", "zcoinbank", "pilotbot"])
    proof = await worker.observe(
        event(username="NewRegular", message="Hey PilotBot, clever joke."), "trace"
    )
    assert proof is not None and proof.user_id == "NewRegular"
    assert await worker.observe(event(username="VHSOracle"), "trace") is None
    guidance = {
        "bot_id": "bot",
        "room_id": "room",
        "user_id": "NewRegular",
        "epoch": 2,
        "generation": {
            "profile_revision": "7",
            "room_sequence": "3",
            "relationship_revision": "2",
            "memory_policy_revision": "legacy",
        },
        "tone": "warm",
        "pacing": "neutral",
        "familiarity": "familiar",
        "persona": "An original synthetic broadcaster.",
        "facet_cues": ["Comic playfulness: an inventive turn on a supplied detail"],
    }
    with patch("kryten_llm.components.live_facets.reply_context", AsyncMock(return_value=guidance)):
        attempt = await worker.begin_reply(proof)
    assert attempt.persona == guidance["persona"]
    assert (
        attempt.generation.profile_revision == "7" and "Comic playfulness" in attempt.instructions
    )
    worker.memory = SimpleNamespace(
        recall_personal=AsyncMock(return_value=["Uses blue trailer sleeves."])
    )
    assert "blue trailer sleeves" in await worker.recall(proof, "The trailer sleeves arrived.")
    assert await worker.recall(proof, "The trailer sleeves arrived again.") == ""
    assert "blue trailer sleeves" in await worker.recall(proof, "What did I say about my sleeves?")
    import asyncio

    worker.callbacks.clear()
    worker.memory.recall_personal.reset_mock()
    callbacks = await asyncio.gather(
        worker.recall(proof, "The blue trailer sleeves arrived."),
        worker.recall(proof, "The blue trailer sleeves arrived."),
    )
    assert sum(bool(result) for result in callbacks) == 1
    worker.memory.recall_personal.assert_awaited_once()
    ledger.fetchval.return_value = True
    with patch(
        "kryten_llm.components.live_facets.reply_context", AsyncMock(return_value=guidance)
    ) as read:
        erased = await worker.begin_reply(proof)
    assert erased.generation.profile_revision == "legacy"
    read.assert_not_awaited()


async def test_custom_facet_scoring_receives_endpoint_semantics_and_bounds():
    import json

    worker, _, _ = live()
    proof = await worker.observe(event(), "trace")
    worker.model = SimpleNamespace(
        generate_response=AsyncMock(
            return_value=SimpleNamespace(
                content='{"facets":[],"warmth":"unchanged","ease":"unchanged","confidence":"high"}'
            )
        )
    )
    facet = {
        "key": "custom_wonder",
        "name": "Wonder",
        "description": "Curiosity about human rituals",
        "min": -1.0,
        "max": 1.0,
        "baseline": 0.2,
        "tags": {"low": "literal", "mid": "attentive", "high": "delighted curiosity"},
    }
    await worker._score(
        SimpleNamespace(
            source_message_id=proof.source_message_id,
            bot_id=proof.bot_id,
            room_id=proof.room_id,
            user_id=proof.user_id,
            previous={"custom_wonder": 0.7},
            resolved={
                "facets": [facet],
                "activeFacetKeys": ["custom_wonder"],
                "baselineVector": {"custom_wonder": 0.4},
                "constraints": {"custom_wonder": {"min": -0.5, "max": 0.8}},
            },
        )
    )
    request = worker.model.generate_response.call_args.args[0]
    payload = json.loads(request.user_prompt)
    definition = payload["facets"][0]
    assert definition["tags"] == facet["tags"]
    assert (definition["min"], definition["max"], definition["baseline"]) == (-1.0, 1.0, 0.4)
    assert definition["constraints"] == {"min": -0.5, "max": 0.8}
    assert payload["prior"] == {"custom_wonder": 0.7}
    assert "CHANGE from prior values" in request.system_prompt
