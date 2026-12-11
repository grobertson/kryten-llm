import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kryten_llm.components.media_tools import MediaToolRunner
from kryten_llm.components.verified_media import LookupPlan, parse_plan
from kryten_llm.models.config import MediaToolsConfig
from kryten_llm.models.phase3 import LLMRequest, LLMResponse


def response(content):
    return LLMResponse(content, "large", "gemma", tokens_used=20, api_mode="chat_completions")


def plan(**updates):
    return LookupPlan(
        media_request=True, title="The Thing", media_type="movie", year=1982, **updates
    ).model_dump_json()


class Broker:
    def __init__(self, *, ambiguous=False, error=False):
        self.ambiguous, self.error = ambiguous, error
        self.session = SimpleNamespace(call_tool=AsyncMock(side_effect=self.call))

    @asynccontextmanager
    async def connect(self):
        tools = [
            {"function": {"name": n, "parameters": {"type": "object"}}}
            for n in ("search_media", "get_media_details", "get_media_credits")
        ]
        yield self.session, tools

    async def call(self, name, args, **kwargs):
        if self.error:
            data = {"ok": False, "error": "rate_limited"}
        elif name == "search_media":
            rows = [
                {
                    "title": "The Thing",
                    "media_type": "movie",
                    "tmdb_id": 10,
                    "release_date": "1982-01-01",
                }
            ]
            if self.ambiguous:
                rows.append({**rows[0], "tmdb_id": 20})
            data = {"ok": True, "results": rows}
        elif name == "get_media_credits":
            data = {
                "ok": True,
                "results": [{"name": "Fixture Editor", "job": "Editor"}],
                "total": 1,
                "total_available": 100,
            }
        else:
            data = {
                "ok": True,
                "title": "The Thing",
                "overview": "An Antarctic team encounters an alien.",
                "runtime_minutes": 109,
                "crew": [{"name": "not requested", "job": "Director"}],
                "source_url": "https://www.themoviedb.org/movie/10",
            }
        return SimpleNamespace(isError=False, structuredContent=data)


async def run(
    outputs,
    *,
    query="Tell me about The Thing (1982)",
    broker=None,
    fence=None,
    options=None,
    messages=None,
):
    manager = SimpleNamespace(
        generate_response=AsyncMock(side_effect=[response(x) for x in outputs])
    )
    broker = broker or Broker()
    result = await MediaToolRunner(
        options or MediaToolsConfig(enabled=True, mode="verified", provider="large", max_calls=4),
        client=broker,
    ).generate(
        manager,
        LLMRequest("Persona", query, messages=messages),
        query=query,
        context_budget=12000,
        fence=fence or AsyncMock(return_value=True),
    )
    return result, manager, broker


async def test_automatic_lookup_never_depends_on_a_native_tool_call():
    result, manager, broker = await run([plan(), "An Antarctic team encounters an alien."])
    assert result.content.endswith("(TMDB)") and len(result.content) <= 224
    assert [c.args[0] for c in broker.session.call_tool.await_args_list] == [
        "search_media",
        "get_media_details",
    ]
    assert all(
        c.args[0].tools is None and c.args[0].provider_list == ["large"]
        for c in manager.generate_response.await_args_list
    )
    assert all(
        "not requested" not in c.args[0].messages[-1]["content"]
        for c in manager.generate_response.await_args_list
    )


async def test_full_credit_filter_is_requested_before_answer():
    result, _, broker = await run(
        [plan(fields=["credits"], credit_job="Editor"), "Fixture Editor edited it."],
        query="Who edited The Thing (1982)?",
    )
    assert result and broker.session.call_tool.await_args_list[-1].args == (
        "get_media_credits",
        {"media_type": "movie", "tmdb_id": 10, "limit": 10, "job": "Editor"},
    )
    assert "Fixture Editor" in result.content


async def test_nonmedia_preserves_original_provider_request_without_network():
    result, manager, broker = await run(
        [LookupPlan(media_request=False).model_dump_json(), "Goodnight!"], query="Goodnight!"
    )
    broker.session.call_tool.assert_not_awaited()
    assert (
        result.content == "Goodnight!"
        and manager.generate_response.await_args.args[0].provider_list is None
    )


async def test_ambiguity_does_not_fetch_an_arbitrary_title():
    result, manager, broker = await run([plan()], broker=Broker(ambiguous=True))
    assert "Which" in result.content and broker.session.call_tool.await_count == 1
    assert manager.generate_response.await_count == 1


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        plan().replace('"year":1982', '"year":1999'),
        plan().replace('"tmdb_id":10', '"tmdb_id":999') + " garbage",
    ],
)
async def test_invalid_or_invented_plans_fail_before_mcp(bad):
    result, _, broker = await run([bad, bad])
    broker.session.call_tool.assert_not_awaited()
    assert result.finish_reason == "verification_invalid_plan"


async def test_one_enclosing_json_fence_is_accepted():
    result, _, broker = await run(["```json\n" + plan() + "\n```", "It is set in Antarctica."])
    assert result and broker.session.call_tool.await_count == 2
    with pytest.raises(ValueError):
        parse_plan("commentary " + plan())


async def test_oversized_answer_gets_one_rewrite_instead_of_chat_splitting():
    result, manager, _ = await run(
        [plan(), "word " * 100, "An Antarctic team encounters an alien."]
    )
    assert len(result.content) <= 224 and manager.generate_response.await_count == 3
    assert any(e.get("stage") == "shorten" for e in result.tool_evidence)


async def test_two_bad_drafts_produce_a_short_controlled_reply():
    result, _, _ = await run([plan(), "word " * 100, "word " * 100])
    assert len(result.content) <= 224 and result.finish_reason == "reply_limit"


async def test_api_failure_never_becomes_a_model_claimed_lookup():
    result, manager, _ = await run([plan()], broker=Broker(error=True))
    assert result.finish_reason == "verification_tool_error" and "couldn't verify" in result.content
    assert manager.generate_response.await_count == 1


async def test_erasure_after_search_prevents_details_and_answer():
    broker = Broker()
    erased = False
    original = broker.call

    async def call(name, args, **kwargs):
        nonlocal erased
        result = await original(name, args, **kwargs)
        erased = name == "search_media"
        return result

    broker.session.call_tool.side_effect = call
    result, manager, broker = await run(
        [plan()], broker=broker, fence=AsyncMock(side_effect=lambda: not erased)
    )
    assert result is None and manager.generate_response.await_count == 1
    assert broker.session.call_tool.await_count <= 1


async def test_stalled_planner_is_cancelled_by_total_deadline():
    cancelled = asyncio.Event()

    async def stalled(request):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    manager = SimpleNamespace(generate_response=stalled)
    opts = MediaToolsConfig(mode="verified", max_calls=4).model_copy(
        update={"workflow_timeout_seconds": 0.01}
    )
    result = await MediaToolRunner(opts, client=Broker()).generate(
        manager,
        LLMRequest("s", "u"),
        query="The Thing",
        context_budget=12000,
        fence=AsyncMock(return_value=True),
    )
    assert result.finish_reason == "verification_timeout" and cancelled.is_set()


async def test_room_snapshot_is_not_used_to_resolve_someone_elses_title():
    messages = [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "OtherUser said The Thing (1982)"},
        {"role": "user", "content": "Who directed it?"},
    ]
    result, manager, broker = await run(
        [plan(), plan()], query="Who directed it?", messages=messages
    )
    assert (
        "OtherUser"
        not in manager.generate_response.await_args_list[0].args[0].messages[-1]["content"]
    )
    assert result.finish_reason == "verification_invalid_plan"
    broker.session.call_tool.assert_not_awaited()


@pytest.mark.parametrize("season,episode,scope", [(0, None, "season"), (1, 9, "episode")])
async def test_tv_scope_is_forwarded_without_invented_numbers(season, episode, scope):
    value = LookupPlan(
        media_request=True,
        title="The Thing",
        media_type="tv",
        scope=scope,
        season_number=season,
        episode_number=episode,
        fields=["credits"],
        credit_job="Guest",
    )
    broker = Broker()
    original = broker.call

    async def call(name, args, **kwargs):
        result = await original(name, args, **kwargs)
        if name == "search_media":
            result.structuredContent["results"][0]["media_type"] = "tv"
        return result

    broker.session.call_tool.side_effect = call
    result, _, _ = await run(
        [value.model_dump_json(), "Fixture guest appears."],
        query=f"Who guests in The Thing season {season}"
        + (f" episode {episode}?" if episode else "?"),
        broker=broker,
    )
    assert (
        result and broker.session.call_tool.await_args_list[-1].args[1]["season_number"] == season
    )
    assert broker.session.call_tool.await_args_list[-1].args[1].get("episode_number") == episode


async def test_missing_episode_scope_asks_for_numbers_without_guessing():
    value = LookupPlan(
        media_request=True,
        title="The Thing",
        media_type="tv",
        scope="episode",
        episode_title="Pilot",
    )
    result, _, broker = await run(
        [value.model_dump_json()], query="Who guests in The Thing episode Pilot?"
    )
    assert "Which season" in result.content
    broker.session.call_tool.assert_not_awaited()


async def test_unused_null_selectors_on_nonmedia_are_ignored_without_network():
    value = json.dumps({"media_request": False, "media_type": None, "scope": None, "fields": None})
    result, _, broker = await run([value, "Goodnight!"], query="Goodnight!")
    assert result.content == "Goodnight!"
    broker.session.call_tool.assert_not_awaited()


async def test_nonmedia_keeps_its_original_timeout():
    count = 0

    async def generate(request):
        nonlocal count
        count += 1
        if count == 1:
            return response(LookupPlan(media_request=False).model_dump_json())
        await asyncio.sleep(0.04)
        return response("An ordinary answer.")

    opts = MediaToolsConfig(mode="verified", max_calls=4).model_copy(
        update={"workflow_timeout_seconds": 0.02}
    )
    result = await MediaToolRunner(opts, client=Broker()).generate(
        SimpleNamespace(generate_response=generate),
        LLMRequest("s", "u"),
        query="How are you?",
        context_budget=12000,
        fence=AsyncMock(return_value=True),
    )
    assert result.content == "An ordinary answer."


async def test_admitted_same_person_dialogue_resolves_a_followup():
    messages = [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "unrelated room snapshot"},
        {"role": "user", "content": "Tell me about The Thing (1982)"},
        {"role": "assistant", "content": "An Antarctic team encounters an alien. (TMDB)"},
        {"role": "user", "content": "Who edited it?"},
    ]
    result, _, broker = await run(
        [plan(fields=["credits"], credit_job="Editor"), "Fixture Editor edited it."],
        query="Who edited it?",
        messages=messages,
    )
    assert result and broker.session.call_tool.await_args_list[0].args[1]["query"] == "The Thing"


async def test_oversized_synopsis_is_projected_instead_of_discarding_all_facts():
    broker = Broker()
    original = broker.call

    async def call(name, args, **kwargs):
        result = await original(name, args, **kwargs)
        if name == "get_media_details":
            result.structuredContent["overview"] = "An Antarctic team encounters an alien. " * 100
        return result

    broker.session.call_tool.side_effect = call
    result, manager, _ = await run(
        [plan(), "An Antarctic team encounters an alien."],
        broker=broker,
        options=MediaToolsConfig(mode="verified", max_calls=4, result_char_budget=1000),
    )
    assert result and any(e["phase"] == "projection" for e in result.tool_evidence)
    assert len(manager.generate_response.await_args.args[0].messages[-1]["content"]) < 1200


async def test_extra_id_in_plan_cannot_bypass_search():
    value = json.dumps({"media_request": True, "title": "The Thing", "tmdb_id": 999})
    result, _, broker = await run([value, value])
    assert result.finish_reason == "verification_invalid_plan"
    broker.session.call_tool.assert_not_awaited()


async def test_busy_primary_leaves_time_for_qualified_fallback():
    requests = []

    async def generate(request):
        requests.append(request)
        if request.provider_list == ["large"]:
            await asyncio.sleep(1)
        if request.response_format:
            return response(plan())
        return response("An Antarctic team encounters an alien.")

    options = MediaToolsConfig(
        mode="verified", provider="large", fallback_providers=["small"], max_calls=4
    ).model_copy(update={"model_attempt_timeout_seconds": 0.01})
    result = await MediaToolRunner(options, client=Broker()).generate(
        SimpleNamespace(generate_response=generate),
        LLMRequest("s", "u"),
        query="Tell me about The Thing (1982)",
        context_budget=12000,
        fence=AsyncMock(return_value=True),
    )
    assert result.content.endswith("(TMDB)")
    assert [r.provider_list for r in requests] == [["large"], ["small"], ["large"], ["small"]]
    assert sum(e.get("status") == "timeout" for e in result.tool_evidence) == 2


async def test_unsupported_speculative_riff_is_rewritten_before_attribution():
    result, manager, _ = await run(
        [
            plan(),
            "An Antarctic team encounters an alien. I wonder if the alien has a union?",
            "An Antarctic team encounters an alien.",
        ]
    )
    assert result.content == "An Antarctic team encounters an alien. (TMDB)"
    assert manager.generate_response.await_count == 3


async def test_factual_synthesis_is_not_overridden_by_conversational_riff_rules():
    result, manager, _ = await run(
        [plan(), "An Antarctic team encounters an alien."],
        messages=[
            {"role": "system", "content": "Always speculate about cinematic DNA."},
            {"role": "user", "content": "room snapshot"},
            {"role": "user", "content": "Tell me about The Thing (1982)"},
        ],
    )
    assert result.content.endswith("(TMDB)")
    assert (
        "cinematic DNA" not in manager.generate_response.await_args.args[0].messages[0]["content"]
    )
