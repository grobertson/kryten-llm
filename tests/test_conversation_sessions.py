from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest

pytest.importorskip("kryten_personality")
from kryten_llm.components.conversation_sessions import (
    ConversationSessions,
    PreparedConversation,
    compose_messages,
    visible_echo,
)
from kryten_llm.components.llm_manager import LLMManager
from kryten_llm.models.config import ConversationConfig
from kryten_llm.models.phase3 import LLMRequest


def test_bounded_configuration_and_fresh_context_is_not_part_of_saved_dialogue():
    assert visible_echo("<span>A &amp; B: &lt;tag&gt;</span>") == "A & B: <tag>"
    assert ConversationConfig().mode == "off"
    with pytest.raises(ValueError):
        ConversationConfig(mode="stateful")
    with pytest.raises(ValueError):
        ConversationConfig(idle_seconds=600, lifetime_seconds=30)
    entries = [
        {"role": "user", "content": "Earlier question"},
        {"role": "assistant", "content": "Delivered answer"},
        {"role": "user", "content": "And now?"},
    ]
    messages = compose_messages("CURRENT_GUIDANCE", "CURRENT_MEDIA_AND_NOTES", entries, "Ada")
    assert messages[-3:] == entries and len(entries) == 3
    assert sum("CURRENT_MEDIA" in m["content"] for m in messages) == 1


@pytest.mark.parametrize("mode", ["responses", "chat_completions"])
async def test_provider_preserves_explicit_roles_and_never_stores_backend_state(llm_config, mode):
    manager = LLMManager(llm_config)
    api = mode
    provider = next(iter(manager.providers.values())).model_copy(update={"api_mode": mode})
    response = MagicMock(status=200)
    response.json = AsyncMock(
        return_value=(
            {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "The answer."}],
                    }
                ],
            }
            if api == "responses"
            else {"choices": [{"message": {"content": "The answer."}, "finish_reason": "stop"}]}
        )
    )
    session = MagicMock()
    session.__aenter__.return_value = session
    session.post.return_value.__aenter__.return_value = response
    messages = compose_messages(
        "system",
        "fresh",
        [
            {"role": "user", "content": "Remember Blue Lantern"},
            {"role": "assistant", "content": "Blue Lantern"},
            {"role": "user", "content": "What was it?"},
        ],
        "Ada",
    )
    with patch("aiohttp.ClientSession", return_value=session):
        result = await manager._call_openai_provider(
            provider,
            provider.name,
            LLMRequest(
                "legacy",
                "legacy",
                messages=messages,
            ),
        )
    payload = session.post.call_args.kwargs["json"]
    assert session.post.call_args.args[0].endswith(
        "/responses" if api == "responses" else "/chat/completions"
    )
    assert "responses_provider" not in LLMRequest.__dataclass_fields__
    assert payload["input" if api == "responses" else "messages"] == messages
    assert payload.get("store") is (False if api == "responses" else None)
    assert result.api_mode == api
    assert "previous_response_id" not in payload and result.content == "The answer."


async def test_pending_erasure_rejects_preparation_and_rechecks_after_generation(llm_config):
    live = SimpleNamespace(
        state=Mock(), character="Bot", _erasure_blocks=AsyncMock(return_value=True)
    )
    sessions = ConversationSessions(live, llm_config)
    sessions.store.begin = AsyncMock()
    observation = SimpleNamespace(
        admission="admitted", user_id="Ada", source_time=datetime.now(timezone.utc)
    )
    assert (
        await sessions.begin(
            observation, revision="1", text="Hi", system="s", context="c", participants={"Bo"}
        )
        == "stale"
    )
    sessions.store.begin.assert_not_awaited()
    prepared = PreparedConversation(Mock(), [], {"Ada", "Bo"}, observation.source_time, {})
    assert not await sessions.current(prepared)


async def test_echo_requires_live_own_account_and_exact_route(llm_config):
    from tests.test_live_facets import event, live

    worker, _, _ = live()
    sessions = ConversationSessions(worker, llm_config)
    sessions.store.echo = AsyncMock(return_value=True)
    for message in [
        event(),
        event(username="PilotBot", channel="wrong"),
        event(username="PilotBot", shadow=True),
    ]:
        await sessions.echo(message)
    sessions.store.echo.assert_not_awaited()
    await sessions.echo(event(username="PilotBot", message="Observed public answer"))
    sessions.store.echo.assert_awaited_once()


async def test_inspection_evidence_expires_and_is_hidden_during_erasure(llm_config):
    from collections import deque

    from kryten_llm.components.command_handler import CommandHandler

    live = SimpleNamespace(
        state=Mock(), character="Bot", _erasure_blocks=AsyncMock(return_value=False)
    )
    sessions = ConversationSessions(live, llm_config)
    sessions.store.active = AsyncMock(return_value=False)
    old = SimpleNamespace(
        metadata={
            "conversation": {
                "session_id": "expired",
                "source_time": datetime.now(timezone.utc).isoformat(),
                "context_participants": ["Ada"],
            }
        }
    )
    baseline = SimpleNamespace(metadata={})
    handler = CommandHandler(Mock())
    handler._context_log = deque([old, baseline], maxlen=100)
    handler.context_guard = sessions.evidence_allowed
    await handler.prune_context()
    assert list(handler._context_log) == [baseline]
    sessions.store.active.return_value = True
    live._erasure_blocks.return_value = True
    assert not await sessions.evidence_allowed(old)


@pytest.mark.parametrize("case", ["delivered", "rejected", "erased", "partial", "trigger"])
async def test_service_delivery_and_mention_scope(minimal_config_dict, case):
    from kryten_llm.components.facet_runtime import FacetRuntime
    from tests.test_facet_runtime import ROUTE, event, identify, make_service

    settings = {
        **minimal_config_dict,
        "conversation": {"mode": "reconstructed"},
        "personality": {"character_name": "FixtureBot", "name_variations": ["fixturebot"]},
    }
    runtime = FacetRuntime(ROUTE, Mock(publish_jetstream=AsyncMock()), identify)
    service = make_service(settings, runtime)
    service.config.testing.dry_run = False
    service.config.message_processing.split_delay_seconds = 0
    prepared = PreparedConversation(
        Mock(),
        compose_messages(
            "fresh",
            "snapshot",
            [
                {"role": "user", "content": "Earlier"},
                {"role": "assistant", "content": "Actually delivered"},
                {"role": "user", "content": "Now"},
            ],
            "SyntheticAda",
        ),
        {"SyntheticAda"},
        datetime.now(timezone.utc),
        {"mode": "reconstructed"},
    )
    store = SimpleNamespace(
        prepare=AsyncMock(return_value=True), arm=AsyncMock(return_value=True), finish=AsyncMock()
    )
    sessions = SimpleNamespace(
        echo=AsyncMock(),
        begin=AsyncMock(return_value=prepared),
        current=AsyncMock(return_value=case != "erased"),
        store=store,
    )
    original = runtime.observe

    async def observe(e, trace):
        return original(e, trace)

    async def begin_reply(obs):
        attempt = runtime.begin_reply(obs)
        attempt.generation = attempt.generation.model_copy(update={"profile_revision": "1"})
        return attempt

    service._live_facets = SimpleNamespace(
        runtime=runtime,
        conversations=sessions,
        observe=observe,
        begin_reply=begin_reply,
        recall=AsyncMock(return_value=""),
        offer_ambient=Mock(),
        record_fact=Mock(),
    )
    service._context_pipeline.build.return_value = {
        "recent_messages": [
            {"username": "SyntheticAda", "message": "Duplicate own dialogue"},
            {"username": "Bo", "message": "Surrounding public chat"},
        ]
    }
    service.response_formatter.format_response = Mock(return_value=["First", "Second"])
    service.validator.validate = Mock(
        return_value=SimpleNamespace(valid=case != "rejected", reason="fixture", severity="low")
    )
    service.client.send_chat = AsyncMock(
        side_effect=["dispatch", TimeoutError("uncertain")] if case == "partial" else None,
        return_value="dispatch",
    )
    service._handle_error = Mock()
    if case == "trigger":
        from kryten_llm.models.events import TriggerResult

        service.trigger_engine.check_triggers = AsyncMock(
            return_value=TriggerResult(
                triggered=True, trigger_type="trigger", trigger_name="fixture", priority=5
            )
        )
    await service._handle_chat_message(event(1, "FixtureBot, read the synthetic report."))
    if case == "trigger":
        sessions.begin.assert_not_awaited()
        assert service.llm_manager.generate_response.await_args.args[0].messages is None
    else:
        sessions.begin.assert_awaited_once()
        assert sessions.begin.await_args.kwargs["participants"] == {"Bo"}
        assert (
            service.llm_manager.generate_response.await_args.args[0].messages == prepared.messages
        )
        store.finish.assert_awaited_once_with(prepared.turn)
        if case in ("rejected", "erased"):
            service.client.send_chat.assert_not_awaited()
        else:
            assert service.client.send_chat.await_count == 2
            assert store.arm.await_count == 2
