import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from kryten import ChatMessageEvent

from kryten_llm.components.library_checkout import LibraryCheckout, receipt
from kryten_llm.models.config import LibraryCheckoutConfig
from kryten_llm.models.phase3 import LLMResponse


def event(message, user="Alice", **updates):
    return ChatMessageEvent(
        username=user,
        message=message,
        timestamp=datetime.now(timezone.utc),
        rank=1,
        channel="Channel-Z",
        domain="cytu.be",
        correlation_id="source-1",
        **updates,
    )


@pytest.fixture
def workflow(monkeypatch):
    async def bind(*args):
        return AsyncMock(return_value=True)

    monkeypatch.setattr("kryten_llm.components.library_checkout.bind_media_fence", bind)
    service = SimpleNamespace(
        config=SimpleNamespace(
            library_checkout=SimpleNamespace(enabled=True),
            personality=SimpleNamespace(character_name="FaxHeadroom"),
            testing=SimpleNamespace(dry_run=False),
            formatting=SimpleNamespace(max_message_length=224),
        ),
        start_time=time.time() - 10,
        _live_facets=SimpleNamespace(state=SimpleNamespace(fetchval=AsyncMock(return_value=6))),
        client=SimpleNamespace(send_chat=AsyncMock()),
        llm_manager=SimpleNamespace(generate_response=AsyncMock()),
    )
    observation = SimpleNamespace(admission="admitted", bot_id="pilot", user_id="Alice")
    client = SimpleNamespace(call=AsyncMock())
    return (
        LibraryCheckout(LibraryCheckoutConfig(enabled=True), client=client),
        service,
        observation,
        client,
    )


@pytest.mark.parametrize("message", [" A7K2 ", "FaxHeadroom confirm a7k2"])
async def test_both_confirmation_forms_are_deterministic(workflow, message):
    flow, service, observation, client = workflow
    client.call.side_effect = [
        {"status": "quoted", "code": "A7K2", "title": "The Film", "cost_z": 100},
        {"status": "queued", "code": "A7K2", "title": "The Film", "cost_z": 100, "uid": 42},
    ]
    assert await flow.handle(service, event(message), observation)
    assert [c.args[1] for c in client.call.call_args_list] == [
        "get_queue_request_status",
        "confirm_queue_quote",
    ]
    assert client.call.call_args.args[0].username == "Alice"
    service.llm_manager.generate_response.assert_not_called()
    assert service.client.send_chat.call_args.args[1] == 'Queued "The Film" for 100 Z.'


async def test_wrong_actor_bare_code_does_not_confirm(workflow):
    flow, service, observation, client = workflow
    client.call.return_value = {"status": "not_found"}
    observation.user_id = "Bob"
    assert not await flow.handle(service, event("A7K2", "Bob"), observation)
    assert [c.args[1] for c in client.call.call_args_list] == ["get_queue_request_status"]
    service.client.send_chat.assert_not_called()


@pytest.mark.parametrize("message", ["I saw A7K2 in chat", "A7K2 please", '"A7K2"', "THAT"])
async def test_embedded_codes_and_ordinary_words_do_not_enter_checkout(workflow, message):
    flow, service, observation, client = workflow
    assert not await flow.handle(service, event(message), observation)
    client.call.assert_not_called()


async def test_quote_is_grounded_in_returned_library_item(workflow):
    flow, service, observation, client = workflow
    service.llm_manager.generate_response.return_value = LLMResponse(
        json.dumps({"intent": "queue", "query": "The Film", "choice": None}), "test", "test"
    )
    client.call.side_effect = [
        {
            "status": "ok",
            "items": [{"item_token": "film1", "title": "The Film (1982)", "duration_sec": 600}],
        },
        {"status": "quoted", "code": "A7K2", "title": "The Film (1982)", "cost_z": 100},
    ]
    assert await flow.handle(service, event("FaxHeadroom queue The Film"), observation)
    assert client.call.call_args.args[1:] == ("quote_queue_item", {"item_token": "film1"})
    assert "100 Z" in service.client.send_chat.call_args.args[1]
    assert "A7K2" in service.client.send_chat.call_args.args[1]


async def test_hallucinated_title_never_reaches_tools(workflow):
    flow, service, observation, client = workflow
    service.llm_manager.generate_response.return_value = LLMResponse(
        json.dumps({"intent": "queue", "query": "Invented Title", "choice": None}), "test", "test"
    )
    assert await flow.handle(service, event("FaxHeadroom queue The Film"), observation)
    client.call.assert_not_called()


@pytest.mark.parametrize("admission", ["blocked", "unregistered", None])
async def test_non_admitted_actor_cannot_authorize(workflow, admission):
    flow, service, observation, client = workflow
    observation.admission = admission
    assert not await flow.handle(service, event("A7K2"), observation)
    client.call.assert_not_called()


def test_transactional_replies_fit_public_message_limit():
    quote = {"status": "quoted", "title": "A" * 120, "code": "A7K2", "cost_z": 100000}
    assert len(receipt(quote, "FaxHeadroom")) <= 224
    assert "balance" not in receipt(quote, "FaxHeadroom").casefold()
    quote["status"] = "review_required"
    assert "queued" not in receipt(quote, "FaxHeadroom").casefold()


async def test_missing_wire_rank_uses_the_verified_admission(workflow):
    flow, service, observation, client = workflow
    client.call.side_effect = [
        {"status": "quoted", "code": "A7K2"},
        {"status": "queued", "code": "A7K2", "title": "The Film", "cost_z": 100},
    ]
    raw_rank_missing = event("A7K2").model_copy(update={"rank": 0})
    assert await flow.handle(service, raw_rank_missing, observation)
    assert client.call.call_args.args[1] == "confirm_queue_quote"


async def test_admission_for_another_actor_cannot_authorize(workflow):
    flow, service, observation, client = workflow
    assert not await flow.handle(service, event("A7K2", "Bob"), observation)
    client.call.assert_not_called()


async def test_runtime_disable_stops_existing_coordinator(workflow):
    flow, service, observation, client = workflow
    service.config.library_checkout.enabled = False
    assert not await flow.handle(service, event("A7K2"), observation)
    client.call.assert_not_called()


@pytest.mark.parametrize("body", ["A7K2", "2", "queue it"])
async def test_real_chat_intake_admits_bare_code_before_ambient_and_mentions(llm_config, body):
    from unittest.mock import Mock

    from kryten_llm.service import LLMService

    service = object.__new__(LLMService)
    service.config = llm_config
    service.config.library_checkout.enabled = True
    service.config.conversation.mode = "off"
    service.start_time = time.time() - 10
    service.health_monitor = None
    service._facet_runtime = None
    proof = SimpleNamespace(admission="admitted", user_id="Alice", bot_id="pilot")
    live = SimpleNamespace(
        runtime=object(),
        address=__import__("re").compile("FaxHeadroom", __import__("re").I),
        observe=AsyncMock(return_value=proof),
        offer_ambient=Mock(),
    )
    service._live_facets = live
    coordinator = SimpleNamespace(
        handle=AsyncMock(return_value=True), accepts_followup=lambda *args: body != "A7K2"
    )
    service._library_checkout = coordinator
    message = event(body).model_copy(update={"rank": 0})
    service.listener = SimpleNamespace(
        filter_message=AsyncMock(
            return_value={
                "username": "Alice",
                "msg": body,
                "time": int(time.time()),
                "meta": {"rank": 0},
            }
        )
    )
    await service._handle_chat_message(message)
    live.offer_ambient.assert_not_called()
    assert live.observe.call_args.kwargs["checkout_control"] is True
    assert coordinator.handle.call_args.args == (service, message, proof)


@pytest.mark.parametrize(
    "message", ["FaxHeadroom got any Blade Runner?", "FaxHeadroom could you put Blade Runner on?"]
)
async def test_natural_requests_reach_classifier_without_keyword_gate(workflow, message):
    flow, service, proof, client = workflow
    service.llm_manager.generate_response.return_value = LLMResponse(
        json.dumps({"intent": "queue", "query": "Blade Runner", "choice": None}), "test", "test"
    )
    client.call.side_effect = [
        {"status": "ok", "items": [{"title": "Blade Runner", "item_token": "blade"}]},
        {"status": "quoted", "code": "A7K2", "title": "Blade Runner", "cost_z": 100},
    ]
    assert await flow.handle(service, event(message), proof)
    assert [c.args[1] for c in client.call.call_args_list] == ["search_library", "quote_queue_item"]


@pytest.mark.parametrize(
    "first_intent,selection,expected_quote",
    [
        ("queue", "2", True),
        ("queue", "the second one please", True),
        ("search", "2", False),
        ("search", "queue the second one", True),
    ],
)
async def test_ambiguity_selection_preserves_requester_intent(
    workflow, first_intent, selection, expected_quote
):
    flow, service, proof, client = workflow
    service.llm_manager.generate_response.return_value = LLMResponse(
        json.dumps({"intent": first_intent, "query": "Blade Runner", "choice": None}),
        "test",
        "test",
    )
    client.call.side_effect = [
        {
            "status": "ok",
            "items": [
                {"title": "Blade Runner 1982", "item_token": "old"},
                {"title": "Blade Runner 2049", "item_token": "new"},
            ],
        },
        {"status": "quoted", "code": "A7K2", "title": "Blade Runner 2049", "cost_z": 100},
    ]
    assert await flow.handle(
        service,
        event(
            "FaxHeadroom queue Blade Runner"
            if first_intent == "queue"
            else "FaxHeadroom got Blade Runner?"
        ),
        proof,
    )
    assert flow.accepts_followup(event(selection), "FaxHeadroom")
    assert await flow.handle(
        service, event(selection).model_copy(update={"correlation_id": "source-2"}), proof
    )
    assert service.llm_manager.generate_response.await_count == 1
    assert client.call.await_count == (2 if expected_quote else 1)
    if expected_quote:
        assert client.call.call_args.args[1:] == ("quote_queue_item", {"item_token": "new"})
    else:
        assert await flow.handle(
            service, event("queue it").model_copy(update={"correlation_id": "source-3"}), proof
        )
        assert client.call.call_args.args[1:] == ("quote_queue_item", {"item_token": "new"})


async def test_selection_is_not_shared_across_people_or_rooms_and_expires(workflow):
    from kryten.checkout import CheckoutActor

    flow, service, proof, client = workflow
    msg = event("2")
    actor = CheckoutActor(
        username=msg.username,
        bot="FaxHeadroom",
        domain=msg.domain,
        channel=msg.channel,
        event_id=msg.correlation_id,
        event_time=int(msg.timestamp.timestamp()),
    )
    flow.selections[actor.owner_key] = (
        time.monotonic(),
        [{"title": "Film", "item_token": "one"}],
        False,
    )
    assert flow.accepts_followup(msg, "FaxHeadroom")
    assert not flow.accepts_followup(event("2", "Bob"), "FaxHeadroom")
    assert not flow.accepts_followup(msg.model_copy(update={"channel": "another"}), "FaxHeadroom")
    flow.selections[actor.owner_key] = (time.monotonic() - 301, [], False)
    assert not flow.accepts_followup(msg, "FaxHeadroom")


@pytest.mark.parametrize(
    "message", ["FaxHeadroom top 3 movies of all time?", "FaxHeadroom how are you?"]
)
async def test_opinions_and_conversation_fall_through_without_tools(workflow, message):
    flow, service, proof, client = workflow
    service.llm_manager.generate_response.return_value = LLMResponse(
        json.dumps({"intent": "none", "query": None, "choice": None}), "test", "test"
    )
    assert not await flow.handle(service, event(message), proof)
    client.call.assert_not_called()


async def test_media_selection_without_library_choices_falls_through(workflow):
    flow, service, proof, client = workflow
    service.llm_manager.generate_response.return_value = LLMResponse(
        json.dumps({"intent": "select", "query": None, "choice": 1}), "test", "test"
    )
    assert not await flow.handle(service, event("FaxHeadroom the first one"), proof)
    client.call.assert_not_called()


async def test_person_known_for_fragment_is_not_a_new_library_search(workflow):
    flow, service, proof, client = workflow
    service.llm_manager.generate_response.return_value = LLMResponse(
        json.dumps({"intent": "search", "query": "Evil Dead", "choice": None}), "test", "test"
    )
    assert not await flow.handle(service, event("FaxHeadroom the Evil Dead one"), proof)
    client.call.assert_not_called()
