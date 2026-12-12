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
    current_media=None,
    playback_fence=None,
):
    manager = SimpleNamespace(
        generate_response=AsyncMock(
            side_effect=[x if isinstance(x, LLMResponse) else response(x) for x in outputs]
        )
    )
    broker = broker or Broker()
    result = await MediaToolRunner(
        options or MediaToolsConfig(enabled=True, mode="verified", provider="large", max_calls=4),
        client=broker,
    ).generate(
        manager,
        LLMRequest("Persona", query, messages=messages, current_media=current_media),
        query=query,
        context_budget=12000,
        fence=fence or AsyncMock(return_value=True),
        playback_fence=playback_fence,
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
        {"media_type": "movie", "tmdb_id": 10, "limit": 10, "offset": 0, "job": "Editor"},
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
    assert len(result.content) <= 224 and result.finish_reason == "verified_excerpt"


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


class ExtendedBroker(Broker):
    @asynccontextmanager
    async def connect(self):
        tools = [
            {"function": {"name": n, "parameters": {"type": "object"}}}
            for n in (
                "search_media",
                "get_media_details",
                "get_media_credits",
                "search_people",
                "get_person_credits",
                "search_omdb",
                "get_omdb_details",
            )
        ]
        yield self.session, tools

    async def call(self, name, args, **kwargs):
        if name == "search_people":
            data = {
                "ok": True,
                "results": [
                    {"person_id": 7, "name": "Fixture Person", "known_for": ["Fixture Movie"]}
                ],
            }
        elif name == "get_person_credits":
            data = {
                "ok": True,
                "source": "TMDB",
                "results": [{"title": "Fixture Movie", "job": "Director"}],
                "has_more": True,
                "total": 30,
            }
        elif name == "search_omdb":
            data = {
                "ok": True,
                "results": [{"title": "The Thing", "imdb_id": "tt1234567", "release_date": "1982"}],
            }
        elif name == "get_omdb_details":
            data = {
                "ok": True,
                "source": "OMDb",
                "title": "The Thing",
                "director": "Fixture Director",
                "cast_complete": False,
                "ratings": [{"source": "Fixture", "value": "7/10"}],
            }
        elif name == "search_media" and self.error:
            data = {"ok": False, "error": "rate_limited"}
        else:
            result = await super().call(name, args, **kwargs)
            if name == "get_media_details":
                result.structuredContent["imdb_id"] = "tt1234567"
            return result
        return SimpleNamespace(isError=False, structuredContent=data)


async def test_person_filmography_search_then_returned_id_role_filter():
    output = LookupPlan(
        media_request=True,
        person="Fixture Person",
        media_type="movie",
        fields=["credits"],
        credit_job="Director",
    ).model_dump_json()
    result, _, broker = await run(
        [output, "Films include Fixture Movie."],
        query="What movies did Fixture Person direct?",
        broker=ExtendedBroker(),
    )
    assert "Fixture Movie" in result.content and result.content.endswith("(TMDB)")
    assert [c.args[0] for c in broker.session.call_tool.await_args_list] == [
        "search_people",
        "get_person_credits",
    ]
    assert broker.session.call_tool.call_args.args[1]["person_id"] == 7
    assert broker.session.call_tool.call_args.args[1]["job"] == "Director"


async def test_omdb_fallback_uses_only_id_returned_by_search_and_attributes_source():
    result, _, broker = await run(
        [plan(), "Fixture Director directed it."], broker=ExtendedBroker(error=True)
    )
    assert result.content.endswith("(OMDb)")
    assert [c.args[0] for c in broker.session.call_tool.await_args_list] == [
        "search_media",
        "search_omdb",
        "get_omdb_details",
    ]
    assert broker.session.call_tool.call_args.args[1] == {"imdb_id": "tt1234567"}


async def test_omdb_ratings_supplement_is_bound_to_tmdb_imdb_id():
    result, _, broker = await run(
        [plan(fields=["ratings"]), "Its rating is 7/10."],
        query="The Thing (1982) ratings?",
        broker=ExtendedBroker(),
    )
    assert result.content.endswith("(TMDB + OMDb)")
    assert broker.session.call_tool.call_args.args == ("get_omdb_details", {"imdb_id": "tt1234567"})


async def test_hallucinated_person_name_is_rejected_before_tools():
    bad = LookupPlan(
        media_request=True, person="Invented Name", fields=["credits"]
    ).model_dump_json()
    result, _, broker = await run(
        [bad, bad], query="What movies has Fixture Person been in?", broker=ExtendedBroker()
    )
    assert result.finish_reason == "verification_invalid_plan"
    broker.session.call_tool.assert_not_called()


@pytest.mark.parametrize("hint", ["Fixture Movie", "first"])
async def test_same_name_person_can_be_selected_by_supplied_known_for_or_ordinal(hint):
    broker = ExtendedBroker()
    original = broker.call

    async def call(name, args, **kwargs):
        result = await original(name, args, **kwargs)
        if name == "search_people":
            result.structuredContent["results"].append(
                {"person_id": 8, "name": "Fixture Person", "known_for": ["Another Movie"]}
            )
        return result

    broker.session.call_tool.side_effect = call
    output = LookupPlan(
        media_request=True, person="Fixture Person", person_hint=hint, fields=["credits"]
    ).model_dump_json()
    result, _, broker = await run(
        [output, "Films include Fixture Movie."],
        query=f"Fixture Person, the {hint} one",
        broker=broker,
    )
    assert result.content.endswith("(TMDB)")
    assert broker.session.call_tool.call_args.args[1]["person_id"] == 7


async def test_unsupplied_person_hint_never_reaches_tools():
    output = LookupPlan(
        media_request=True,
        person="Fixture Person",
        person_hint="Invented Movie",
        fields=["credits"],
    ).model_dump_json()
    result, _, broker = await run(
        [output, output], query="Fixture Person filmography?", broker=ExtendedBroker()
    )
    assert result.finish_reason == "verification_invalid_plan"
    broker.session.call_tool.assert_not_called()


async def test_more_cast_uses_next_page_for_same_title_only():
    value = LookupPlan(
        media_request=True, title="The Thing", year=1982, fields=["credits"], credit_job="Cast"
    ).model_dump_json()
    messages = [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "public room"},
        {"role": "user", "content": "Who is in The Thing (1982)?"},
        {"role": "assistant", "content": "The Thing: Cast (page 1) includes Fixture Actor. (TMDB)"},
        {"role": "user", "content": "Who else?"},
    ]
    result, _, broker = await run([value, "More cast."], query="Who else?", messages=messages)
    assert broker.session.call_tool.call_args.args[1]["offset"] == 10


async def test_new_title_does_not_inherit_another_titles_page():
    messages = [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "room"},
        {"role": "assistant", "content": "Other Film: Cast (page 1) includes Someone. (TMDB)"},
    ]
    result, _, broker = await run(
        [plan(fields=["credits"]), "Cast."],
        query="More cast for The Thing (1982)?",
        messages=messages,
    )
    assert broker.session.call_tool.call_args.args[1]["offset"] == 0


async def test_provider_source_labels_are_normalized_to_one_application_label():
    result, _, _ = await run(
        [plan(fields=["ratings"]), "Its rating is 7/10. (OMDb) (TMDB + OMDb)"],
        query="The Thing (1982) ratings?",
        broker=ExtendedBroker(),
    )
    assert result.content == "Its rating is 7/10. (TMDB + OMDb)"


def test_repeated_verified_facts_bypass_only_repetition_validation():
    from kryten_llm.components.validator import ResponseValidator
    from kryten_llm.models.config import ValidationConfig

    validator = ResponseValidator(
        ValidationConfig(check_repetition=True, check_relevance=False, check_inappropriate=False)
    )
    text = "John Carpenter directed The Thing. (TMDB)"
    assert validator.validate(text, "Who directed it?").valid
    assert not validator.validate(text, "Who directed it?").valid
    assert validator.validate(text, "The first one", allow_repeated=True).valid
    assert not validator.validate("", "The first one", allow_repeated=True).valid
    assert not validator.validate(text, "Who directed it?").valid


async def test_known_for_hint_after_person_page_cannot_become_new_movie_question():
    messages = [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "room"},
        {"role": "user", "content": "What movies has Fixture Person been in?"},
        {
            "role": "assistant",
            "content": "Fixture Person: credits (page 1) include Fixture Movie. (TMDB)",
        },
        {"role": "user", "content": "the Fixture Movie one"},
    ]
    result, manager, broker = await run(
        [], query="the Fixture Movie one", broker=ExtendedBroker(), messages=messages
    )
    assert result.finish_reason == "verified_list"
    assert [c.args[0] for c in broker.session.call_tool.await_args_list] == [
        "search_people",
        "get_person_credits",
    ]
    assert broker.session.call_tool.call_args.args[1]["job"] == "Cast"
    manager.generate_response.assert_not_called()


async def test_explicit_playback_uses_trusted_title_and_year_without_room_chat():
    current = {
        "title": "The Thing",
        "year": 1982,
        "display_title": "RiffTrax Presents: The Thing (1982)",
    }
    result, manager, broker = await run(
        [plan(fields=["credits"], credit_job="Director"), "Fixture Director directed it."],
        query="Who directed this movie?",
        current_media=current,
    )
    assert broker.session.call_tool.call_args_list[0].args[1]["query"] == "The Thing"
    payload = json.loads(
        manager.generate_response.call_args_list[0].args[0].messages[-1]["content"]
    )
    assert payload["trusted_current_media"] == current
    assert result.content.endswith("(TMDB)")


async def test_current_media_overrides_old_dialogue_topic():
    old = LookupPlan(
        media_request=True, title="Other Film", year=2011, fields=["credits"]
    ).model_dump_json()
    messages = [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "OtherUser says Wrong Film (2000)"},
        {"role": "user", "content": "Tell me about Other Film (2011)"},
        {"role": "assistant", "content": "Other Film (2011) is a film."},
        {"role": "user", "content": "Who is in this movie?"},
    ]
    result, _, broker = await run(
        [old, "Fixture cast."],
        query="Who is in this movie?",
        messages=messages,
        current_media={"title": "The Thing", "year": 1982, "display_title": "The Thing (1982)"},
    )
    assert broker.session.call_tool.call_args_list[0].args[1] == {
        "query": "The Thing",
        "media_type": "any",
        "year": 1982,
    }


async def test_playback_change_during_lookup_cancels_answer():
    active = True
    broker = Broker()
    original = broker.call

    async def changed(name, args, **kwargs):
        nonlocal active
        result = await original(name, args, **kwargs)
        active = False
        return result

    broker.session.call_tool.side_effect = changed
    result, _, _ = await run(
        [plan()],
        query="Tell me about this movie",
        current_media={"title": "The Thing", "year": 1982, "display_title": "The Thing (1982)"},
        broker=broker,
        playback_fence=AsyncMock(side_effect=lambda: active),
    )
    assert result is None
    assert broker.session.call_tool.await_count == 1


async def test_plain_dialogue_pronoun_does_not_switch_to_playing_movie():
    messages = [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "room"},
        {"role": "user", "content": "Tell me about The Thing (1982)"},
        {"role": "assistant", "content": "A film."},
        {"role": "user", "content": "Who directed it?"},
    ]
    result, _, broker = await run(
        [plan(), "Fixture Director."],
        query="Who directed it?",
        messages=messages,
        current_media={"title": "Other Film", "year": 2011, "display_title": "Other Film (2011)"},
    )
    assert broker.session.call_tool.call_args_list[0].args[1]["query"] == "The Thing"


async def test_current_title_answer_uses_room_metadata_without_a_model_guess():
    result, manager, broker = await run(
        [],
        query="What are we watching?",
        current_media={
            "title": "The Thing",
            "year": 1982,
            "display_title": "RiffTrax Presents: The Thing (1982)",
        },
    )
    assert result.content == "Room title: RiffTrax Presents: The Thing (1982)"
    manager.generate_response.assert_not_called()
    broker.session.call_tool.assert_not_called()


class WikiBroker(ExtendedBroker):
    @asynccontextmanager
    async def connect(self):
        async with super().connect() as (session, tools):
            yield session, tools + [
                {"function": {"name": n, "parameters": {"type": "object"}}}
                for n in ("search_wikipedia", "get_wikipedia_article")
            ]

    async def call(self, name, args, **kwargs):
        if name == "search_wikipedia":
            data = {
                "ok": True,
                "source": "Wikipedia",
                "results": [{"page_id": 4, "title": "The Thing (1982 film)"}],
            }
        elif name == "get_wikipedia_article":
            data = {
                "ok": True,
                "source": "Wikipedia",
                "revision_id": 123,
                "source_url": "https://en.wikipedia.org/w/index.php?oldid=123",
                "excerpt": "Production\nPractical effects were used.",
                "financial_summary": {"budget": "US$15 million (estimated)"},
            }
        else:
            return await super().call(name, args, **kwargs)
        return SimpleNamespace(isError=False, structuredContent=data)


async def test_wikipedia_production_uses_searched_article_id_and_attributes_source():
    result, manager, broker = await run(
        [plan(fields=["production"]), "Practical effects were used. (Wikipedia)"],
        query="The Thing (1982) production facts?",
        broker=WikiBroker(),
    )
    assert result.content == "Practical effects were used. (TMDB + Wikipedia)"
    assert [c.args[0] for c in broker.session.call_tool.call_args_list] == [
        "search_media",
        "get_media_details",
        "search_wikipedia",
        "get_wikipedia_article",
    ]
    assert broker.session.call_tool.call_args.args[1] == {"page_id": 4, "topic": "production"}
    assert "oldid=123" in manager.generate_response.call_args.args[0].messages[-1]["content"]


async def test_compact_rewrite_edits_one_fact_without_resending_dialogue():
    result, manager, _ = await run(
        [plan(fields=["production"]), "Background detail. " * 30, "Practical effects were used."],
        query="Tell me a production fact about The Thing (1982)",
        broker=WikiBroker(),
        messages=[
            {"role": "system", "content": "Persona"},
            {"role": "user", "content": "Excluded room context"},
            {"role": "assistant", "content": "Earlier conversation"},
        ],
    )
    rewrite = manager.generate_response.call_args.args[0].messages
    payload = json.loads(rewrite[-1]["content"])
    assert payload["previous_draft"].startswith("Background detail.")
    assert payload["verified_evidence"]["wikipedia"]["revision_id"] == 123
    assert payload["maximum_characters"] == 140
    assert "admitted_dialogue" not in payload and "resolved_request" not in payload
    assert "Earlier conversation" not in json.dumps(rewrite)
    assert result.content == "Practical effects were used. (TMDB + Wikipedia)"
    validation = [e for e in result.tool_evidence if e["phase"] == "reply_validation"]
    assert validation[0]["rejected"] == ["length"]
    assert validation[1]["rejected"] == []


async def test_truncated_short_draft_is_not_published_as_a_complete_answer():
    unfinished = response("Filming began in")
    unfinished.finish_reason = "length"
    result, manager, _ = await run(
        [plan(), unfinished, "An Antarctic team encounters an alien."]
    )
    assert manager.generate_response.await_count == 3
    assert "Filming began in" not in result.content
    assert any("truncated" in e.get("rejected", []) for e in result.tool_evidence)


async def test_production_fallback_uses_complete_verified_article_paragraph():
    result, _, _ = await run(
        [plan(fields=["production", "overview"]), "word " * 100, "word " * 100],
        query="The Thing (1982) production facts?",
        broker=WikiBroker(),
    )
    assert result.finish_reason == "verified_excerpt"
    assert result.content == "Practical effects were used. (TMDB + Wikipedia)"
    assert "Antarctic team" not in result.content


async def test_production_fallback_never_cuts_a_long_paragraph_or_substitutes_plot():
    class LongArticle(WikiBroker):
        async def call(self, name, args, **kwargs):
            result = await super().call(name, args, **kwargs)
            if name == "get_wikipedia_article":
                result.structuredContent["excerpt"] = "Production\n" + "A long verified fact " * 30 + "."
            return result

    result, _, _ = await run(
        [plan(fields=["production", "overview"]), "word " * 100, "word " * 100],
        query="The Thing (1982) production facts?",
        broker=LongArticle(),
    )
    assert result.finish_reason == "reply_limit"
    assert len(result.content) <= 224
    assert "Antarctic team" not in result.content and "A long verified fact" not in result.content


async def test_financial_rewrite_retains_evidence_and_small_source_budget():
    result, manager, _ = await run(
        [plan(fields=["budget"]), "word " * 100, "Its estimated budget was US$15 million."],
        query="What did The Thing (1982) cost to make?",
        broker=WikiBroker(),
        options=MediaToolsConfig(enabled=True, mode="verified", provider="large", max_calls=4,
                                 reply_char_limit=100),
    )
    payload = json.loads(manager.generate_response.call_args.args[0].messages[-1]["content"])
    assert "estimated" in json.dumps(payload["verified_evidence"])
    assert payload["maximum_characters"] == 100 - len(" (TMDB + Wikipedia)")
    assert result.content == "Its estimated budget was US$15 million. (TMDB + Wikipedia)"
    assert len(result.content) <= 100


async def test_unknown_budget_falls_back_to_wikipedia_without_treating_missing_as_zero():
    result, manager, broker = await run(
        [plan(fields=["budget"]), "Its estimated budget was US$15 million."],
        query="What did The Thing (1982) cost to make?",
        broker=WikiBroker(),
    )
    assert result.content.endswith("(TMDB + Wikipedia)")
    assert broker.session.call_tool.call_args.args[1]["topic"] == "budget"
    assert "estimated" in manager.generate_response.call_args.args[0].messages[-1]["content"]


class StoryBroker(WikiBroker):
    def __init__(self, *, article_error=False, empty=False, wrong_year=False):
        super().__init__()
        self.article_error, self.empty, self.wrong_year = (
            article_error,
            empty,
            wrong_year,
        )

    async def call(self, name, args, **kwargs):
        result = await super().call(name, args, **kwargs)
        data = result.structuredContent
        if name == "search_media":
            data["results"] = [
                {
                    "title": "Die Hard",
                    "media_type": "movie",
                    "tmdb_id": 562,
                    "release_date": "1988-07-15",
                }
            ]
        elif name == "get_media_details":
            data["title"] = "Die Hard"
            # The primary provider omits the holiday, but that cannot establish absence.
            data["overview"] = "A detective fights criminals in a skyscraper."
        elif name == "search_wikipedia":
            data["results"] = [
                {
                    "page_id": 4,
                    "title": "Die Hard (1999 film)" if self.wrong_year else "Die Hard",
                }
            ]
        elif name == "get_wikipedia_article":
            if self.article_error:
                data = {
                    "ok": False,
                    "error": "upstream_unavailable",
                    "source": "Wikipedia",
                }
            else:
                data["excerpt"] = (
                    "" if self.empty else "Plot\nThe story is set at a Christmas Eve party."
                )
        result.structuredContent = data
        return result


@pytest.mark.parametrize(
    "query,fields,topic",
    [
        (
            "Fax Headroom is Die Hard (1988) a Christmas movie?",
            ["plot", "themes"],
            "plot",
        ),
        ("Where is Die Hard (1988) set?", ["plot"], "plot"),
        ("What themes does Die Hard (1988) explore?", ["themes"], "themes"),
        ("Summarize Die Hard (1988) using Wikipedia", ["plot"], "plot"),
    ],
)
async def test_story_questions_fetch_wikipedia_even_when_tmdb_has_a_synopsis(query, fields, topic):
    value = LookupPlan(
        media_request=True,
        title="Die Hard",
        media_type="movie",
        year=1988,
        fields=fields,
    ).model_dump_json()
    result, manager, broker = await run(
        [
            value,
            "It is set at a Christmas Eve party; the Christmas-movie label is debatable.",
        ],
        query=query,
        broker=StoryBroker(),
    )
    assert result.content.endswith("(TMDB + Wikipedia)") and len(result.content) <= 224
    assert [c.args[0] for c in broker.session.call_tool.await_args_list] == [
        "search_media",
        "get_media_details",
        "search_wikipedia",
        "get_wikipedia_article",
    ]
    assert broker.session.call_tool.call_args.args[1] == {"page_id": 4, "topic": topic}
    evidence = manager.generate_response.call_args.args[0].messages[-1]["content"]
    assert "Christmas Eve party" in evidence and "oldid=123" in evidence


@pytest.mark.parametrize("failure", ["article_error", "empty", "wrong_year"])
async def test_unavailable_story_evidence_is_explicit_and_never_a_guessed_article(
    failure,
):
    value = LookupPlan(
        media_request=True, title="Die Hard", year=1988, fields=["plot"]
    ).model_dump_json()
    result, manager, broker = await run(
        [value, "I couldn't verify its holiday setting in this request."],
        query="Is Die Hard (1988) set at Christmas?",
        broker=StoryBroker(**{failure: True}),
    )
    assert "Wikipedia" not in result.content
    evidence = json.loads(manager.generate_response.call_args.args[0].messages[-1]["content"])
    assert evidence["verified_tmdb"]["wikipedia"]["ok"] is False
    if failure == "wrong_year":
        assert broker.session.call_tool.await_count == 3


async def test_capability_answer_knows_targeted_wikipedia_access_without_claiming_a_lookup():
    result, manager, broker = await run(
        [
            LookupPlan(media_request=False).model_dump_json(),
            "I can look up movie facts on Wikipedia.",
        ],
        query="Do you have Wikipedia access?",
        messages=[
            {"role": "system", "content": "Persona"},
            {"role": "user", "content": "Do you have Wikipedia access?"},
        ],
    )
    broker.session.call_tool.assert_not_awaited()
    request = manager.generate_response.call_args.args[0]
    assert "read-only Wikipedia" in request.messages[0]["content"]
    assert "unless tool evidence confirms it" in request.messages[0]["content"]
    assert result.content == "I can look up movie facts on Wikipedia."


async def test_more_cast_retains_cast_role_instead_of_fetching_crew():
    messages = [
        {"role": "system", "content": "persona"},
        {"role": "user", "content": "room"},
        {"role": "user", "content": "Who is in The Thing (1982)?"},
        {"role": "assistant", "content": "The Thing: Cast (page 1) includes Fixture Actor. (TMDB)"},
        {"role": "user", "content": "more"},
    ]
    result, _, broker = await run(
        [plan(fields=["credits"]), "Other cast."], query="more", messages=messages
    )
    assert broker.session.call_tool.call_args.args[1]["job"] == "Cast"
    assert broker.session.call_tool.call_args.args[1]["offset"] == 10


async def test_semantic_playback_reference_can_use_separate_snapshot_without_keyword_gate():
    value = LookupPlan(
        media_request=True, use_current_media=True, title="The Thing", year=1982
    ).model_dump_json()
    result, _, broker = await run(
        [value, "The Thing (1982)."],
        query="Which picture is on?",
        current_media={"title": "The Thing", "year": 1982, "display_title": "The Thing (1982)"},
    )
    assert broker.session.call_tool.call_args_list[0].args[1]["query"] == "The Thing"
