import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest

from kryten_llm.components.llm_manager import LLMManager, _validated_tool_calls
from kryten_llm.components.media_tools import MediaToolRunner, fit_messages, looks_like_media_query
from kryten_llm.models.config import MediaToolsConfig
from kryten_llm.models.phase3 import LLMRequest, LLMResponse

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_media",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 200},
                    "media_type": {"enum": ["movie", "tv", "any"]},
                    "year": {"type": "integer"},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_media_details",
            "parameters": {
                "type": "object",
                "properties": {
                    "media_type": {"enum": ["movie", "tv"]},
                    "tmdb_id": {"type": "integer", "minimum": 1},
                },
                "required": ["media_type", "tmdb_id"],
                "additionalProperties": False,
            },
        },
    },
]


def call(name, args, identity="one"):
    return {
        "id": identity,
        "type": "function",
        "function": {
            "name": name,
            "arguments": json.dumps(args) if isinstance(args, dict) else args,
        },
    }


def answer(content="", calls=()):
    return LLMResponse(
        content,
        "test",
        "fixture",
        tokens_used=20,
        prompt_tokens=10,
        completion_tokens=10,
        tool_calls=list(calls),
        api_mode="chat_completions",
    )


class Broker:
    def __init__(self):
        self.session = SimpleNamespace(
            call_tool=AsyncMock(
                side_effect=[
                    SimpleNamespace(
                        isError=False,
                        structuredContent={
                            "ok": True,
                            "source": "TMDB",
                            "results": [
                                {
                                    "media_type": "movie",
                                    "tmdb_id": 10,
                                    "title": "The Thing",
                                    "release_date": "1982-01-01",
                                }
                            ],
                        },
                    ),
                    SimpleNamespace(
                        isError=False,
                        structuredContent={
                            "ok": True,
                            "source": "TMDB",
                            "crew": [{"name": "Fixture Director", "job": "Director"}],
                        },
                    ),
                ]
            )
        )

    @asynccontextmanager
    async def connect(self):
        yield self.session, SCHEMAS


async def test_search_details_and_final_answer_preserve_correlations_and_fallback_request():
    broker = Broker()
    manager = SimpleNamespace(
        generate_response=AsyncMock(
            side_effect=[
                answer(
                    calls=[
                        call(
                            "search_media",
                            {"query": "The Thing", "media_type": "movie", "year": 1982},
                        )
                    ]
                ),
                answer(
                    calls=[call("get_media_details", {"media_type": "movie", "tmdb_id": 10}, "two")]
                ),
                answer("According to TMDB, Fixture Director directed the film."),
            ]
        )
    )
    request = LLMRequest(
        "persona", "question", temperature=0.8, provider_list=["primary", "fallback"]
    )
    response = await MediaToolRunner(MediaToolsConfig(enabled=True), client=broker).generate(
        manager,
        request,
        query="Who directed The Thing (1982)?",
        context_budget=12000,
        fence=AsyncMock(return_value=True),
    )
    assert response and not response.tool_calls and response.tokens_used == 60
    assert broker.session.call_tool.await_count == 2
    assert [e["tool"] for e in response.tool_evidence if e["phase"] == "call"] == [
        "search_media",
        "get_media_details",
    ]
    sent = manager.generate_response.await_args_list
    assert sent[-1].args[0].tool_choice == "none"
    assert all(
        c.args[0].provider_list == ["primary", "fallback"] and c.args[0].temperature == 0.8
        for c in sent
    )
    messages = response.request_messages
    assert [m["tool_call_id"] for m in messages if m["role"] == "tool"] == ["one", "two"]
    assert all(
        m["role"] == "tool" for m in messages if "Fixture Director" in (m.get("content") or "")
    )


@pytest.mark.parametrize(
    "bad_call",
    [
        call("run_shell", {"command": "bad"}),
        call("search_media", "{"),
        call("get_media_details", {"media_type": "movie", "tmdb_id": 999}),
    ],
)
async def test_invalid_or_guessed_calls_never_reach_mcp(bad_call):
    broker = Broker()
    manager = SimpleNamespace(
        generate_response=AsyncMock(
            side_effect=[answer(calls=[bad_call]), answer("I could not verify that title.")]
        )
    )
    response = await MediaToolRunner(MediaToolsConfig(enabled=True), client=broker).generate(
        manager,
        LLMRequest("s", "u"),
        query="Tell me about this movie",
        context_budget=12000,
        fence=AsyncMock(return_value=True),
    )
    broker.session.call_tool.assert_not_awaited()
    assert response and response.tool_evidence[-1]["result"]["ok"] is False


async def test_repeat_calls_stop_at_limits_and_results_remain_bounded():
    broker = Broker()
    manager = SimpleNamespace(
        generate_response=AsyncMock(
            side_effect=[
                answer(calls=[call("search_media", {"query": "The Thing"}, str(i))])
                for i in range(3)
            ]
        )
    )
    response = await MediaToolRunner(MediaToolsConfig(enabled=True), client=broker).generate(
        manager,
        LLMRequest("s", "u"),
        query="Find The Thing",
        context_budget=12000,
        fence=AsyncMock(return_value=True),
    )
    assert broker.session.call_tool.await_count == 2 and response.finish_reason == "tool_limit"
    assert not response.tool_calls and len(response.content) < 200


async def test_erasure_during_lookup_discards_answer_without_further_generation():
    broker = Broker()
    fence = AsyncMock(side_effect=[True, True, True, True, False])
    manager = SimpleNamespace(
        generate_response=AsyncMock(
            return_value=answer(calls=[call("search_media", {"query": "The Thing"})])
        )
    )
    response = await MediaToolRunner(MediaToolsConfig(enabled=True), client=broker).generate(
        manager, LLMRequest("s", "u"), query="Find The Thing", context_budget=12000, fence=fence
    )
    assert response is None and manager.generate_response.await_count == 1


async def test_workflow_deadline_cancels_a_stalled_model_followup():
    cancelled = asyncio.Event()
    attempts = 0

    async def generate(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return answer(calls=[call("search_media", {"query": "The Thing"})])
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    # Shorten only the test clock; deployed configuration enforces a five-second minimum.
    options = MediaToolsConfig(enabled=True).model_copy(update={"workflow_timeout_seconds": 0.01})
    result = await MediaToolRunner(options, client=Broker()).generate(
        SimpleNamespace(generate_response=generate),
        LLMRequest("s", "u"),
        query="Find The Thing",
        context_budget=12000,
        fence=AsyncMock(return_value=True),
    )
    assert result and result.finish_reason == "tool_timeout" and not result.tool_calls
    assert cancelled.is_set() and attempts == 2
    assert result.tool_evidence[-1] == {"phase": "workflow", "status": "timeout"}


async def test_unavailable_mcp_uses_plain_provider_without_claiming_a_search():
    class Unavailable:
        @asynccontextmanager
        async def connect(self):
            raise OSError("private network details should not be exposed")
            yield

    manager = SimpleNamespace(
        generate_response=AsyncMock(return_value=answer("I cannot verify that right now."))
    )
    response = await MediaToolRunner(MediaToolsConfig(enabled=True), client=Unavailable()).generate(
        manager,
        LLMRequest("s", "u"),
        query="Find The Thing",
        context_budget=12000,
        fence=AsyncMock(return_value=True),
    )
    assert manager.generate_response.await_args.args[0].tools is None
    assert "Do not claim you searched" in response.request_messages[0]["content"]
    assert "private network" not in json.dumps(response.tool_evidence)


def test_config_intent_and_context_reservation():
    assert not MediaToolsConfig().enabled
    with pytest.raises(ValueError):
        MediaToolsConfig(mcp_url="http://secret:password@example/mcp")
    assert looks_like_media_query("Who directed The Thing (1982)?")
    assert looks_like_media_query("What is Zardoz?")
    assert not looks_like_media_query("Goodnight FaxHeadroom!")
    assert not looks_like_media_query("What do you remember about me?")
    request = LLMRequest(
        "immutable persona",
        "u",
        messages=[
            {"role": "system", "content": "immutable persona"},
            {"role": "user", "content": "snapshot " * 1000},
            *(
                [
                    {"role": "user", "content": "prior turn" * 100},
                    {"role": "assistant", "content": "delivered" * 100},
                ]
                * 4
            ),
            {"role": "user", "content": "Latest title question"},
        ],
    )
    messages, trimmed = fit_messages(request, SCHEMAS, 12000, 6000, "Latest title question")
    assert trimmed and messages[-1]["content"] == "Latest title question"
    assert messages[0]["content"].startswith("immutable persona")
    assert sum(len(m.get("content") or "") for m in messages if m["role"] != "system") < 6000
    assert len(request.messages) == 11
    with pytest.raises(ValueError):
        _validated_tool_calls(
            [call("search_media", {"query": "x"}), call("search_media", {"query": "y"})]
        )


@pytest.mark.parametrize("mode", ["chat_completions", "responses"])
async def test_provider_tool_call_and_result_wire_formats(llm_config, mode):
    manager = LLMManager(llm_config)
    provider = next(iter(manager.providers.values())).model_copy(update={"api_mode": mode})
    tool = call("search_media", {"query": "The Thing"})
    output = (
        {
            "output": [
                {
                    "type": "function_call",
                    "call_id": "one",
                    "name": "search_media",
                    "arguments": '{"query":"The Thing"}',
                }
            ],
            "status": "completed",
        }
        if mode == "responses"
        else {
            "choices": [
                {"message": {"content": None, "tool_calls": [tool]}, "finish_reason": "tool_calls"}
            ]
        }
    )
    response = MagicMock(status=200)
    response.json = AsyncMock(return_value=output)
    session = MagicMock()
    session.__aenter__.return_value = session
    session.post.return_value.__aenter__.return_value = response
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "u"},
        {"role": "assistant", "content": None, "tool_calls": [tool]},
        {"role": "tool", "tool_call_id": "one", "content": '{"ok":true}'},
    ]
    with patch("aiohttp.ClientSession", return_value=session):
        result = await manager._call_openai_provider(
            provider, provider.name, LLMRequest("s", "u", messages=messages, tools=SCHEMAS)
        )
    assert result.content == "" and result.tool_calls[0]["id"] == tool["id"]
    assert json.loads(result.tool_calls[0]["function"]["arguments"]) == json.loads(
        tool["function"]["arguments"]
    )
    payload = session.post.call_args.kwargs["json"]
    if mode == "responses":
        assert payload["input"][-1]["type"] == "function_call_output"
        assert payload["input"][-2]["type"] == "function_call"
        assert payload["store"] is False and "function" not in payload["tools"][0]
    else:
        assert payload["messages"][-1]["tool_call_id"] == "one"
    messages.append({"role": "user", "content": "not sent"})
    assert result.request_messages[-1]["role"] == "tool"


@pytest.mark.parametrize(
    "query,should_use", [("Who directed The Thing (1982)?", True), ("Goodnight!", False)]
)
async def test_real_service_only_advertises_media_tools_on_eligible_mentions(
    minimal_config_dict, query, should_use
):
    from kryten_llm.components.facet_runtime import FacetRuntime
    from tests.test_facet_runtime import ROUTE, event, identify, make_service

    runtime = FacetRuntime(ROUTE, Mock(publish_jetstream=AsyncMock()), identify)
    service = make_service(
        {
            **minimal_config_dict,
            "media_tools": {"enabled": True},
            "personality": {"character_name": "FixtureBot", "name_variations": ["fixturebot"]},
        },
        runtime,
    )

    async def observe(e, trace):
        return runtime.observe(e, trace)

    service._live_facets = SimpleNamespace(
        runtime=runtime,
        observe=observe,
        begin_reply=AsyncMock(side_effect=runtime.begin_reply),
        recall=AsyncMock(return_value=""),
        offer_ambient=Mock(),
        record_fact=Mock(),
    )
    service.client.send_chat = AsyncMock(return_value="dispatched")
    runner = SimpleNamespace(
        generate=AsyncMock(return_value=answer("According to TMDB, Fixture Director directed it."))
    )
    with (
        patch(
            "kryten_llm.components.media_tools.bind_media_fence",
            AsyncMock(return_value=AsyncMock(return_value=True)),
        ),
        patch("kryten_llm.components.media_tools.MediaToolRunner", return_value=runner),
    ):
        await service._handle_chat_message(
            event(1, "FixtureBot, " + query, timestamp=datetime.now(timezone.utc))
        )
    assert bool(runner.generate.await_count) == should_use
    service.client.send_chat.assert_awaited_once()
