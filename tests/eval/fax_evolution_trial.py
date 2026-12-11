"""Private, in-memory static/guided comparison using invented conversations."""

from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import logging
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from kryten import ChatMessageEvent
from kryten_personality.composition import compile_composition, recover_facets
from kryten_personality.guidance import reply_context
from kryten_personality.models import BotProfile
from kryten_personality.relationships import evaluate_relationships
from kryten_personality.user_relationships import evaluate as evaluate_axes

from kryten_llm.components.facet_guidance import ReplyGuidance
from kryten_llm.components.live_facets import LiveFacets
from kryten_llm.components.llm_manager import LLMManager
from kryten_llm.components.prompt_builder import PromptBuilder
from kryten_llm.models.config import LiveFacetsConfig, LLMConfig
from kryten_llm.models.phase3 import LLMRequest


def conversation_window(
    history: list[dict[str, str]], user: str, text: str
) -> list[dict[str, str]]:
    """Keep the latest request and each arm's own assistant replies without aliasing."""
    return [dict(message) for message in [*history, {"username": user, "message": text}][-30:]]


async def trial(args):
    raw = json.loads(args.config.read_text(encoding="utf-8"))
    profile = BotProfile.model_validate_json(args.profile.read_text(encoding="utf-8"))
    resolved = compile_composition(profile.facetComposition)
    corpus = json.loads(args.fixture.read_text(encoding="utf-8"))
    assert corpus["synthetic"] is True
    options = dict(
        raw["live_facets"], all_registered_speakers=True, bot_id="fixture", room_id="fixture"
    )
    if args.observer_model:
        for provider in options["observer"]["providers"].values():
            provider["model"] = args.observer_model
    settings = LiveFacetsConfig.model_validate(options)
    config = LLMConfig.model_validate(raw)
    builder = PromptBuilder(config)
    generator = LLMManager(config)
    output = []
    report = {
        "schema_version": 2,
        "independent_assistant_histories": True,
        "fixed_prior": args.fixed_prior,
        "profile": profile.model_dump(mode="json"),
        "mode": "scores_only" if args.scores_only else "static_guided",
        "profile_sha256": sha256(args.profile.read_bytes()).hexdigest(),
        "fixture_sha256": sha256(args.fixture.read_bytes()).hexdigest(),
        "scorer_sha256": sha256(Path(inspect.getfile(LiveFacets)).read_bytes()).hexdigest(),
        "state_engine_sha256": sha256(
            Path(inspect.getfile(compile_composition)).read_bytes()
        ).hexdigest(),
        "observer_models": [provider.model for provider in settings.observer.providers.values()],
        "generation_model": config.llm_providers[config.default_provider].model,
        "generation_temperature": 0.8,
        "trials": output,
    }
    for repeat in range(args.repeats):
        worker = LiveFacets(
            settings,
            "example.test",
            "fixture",
            "FaxHeadroom",
            SimpleNamespace(),
            SimpleNamespace(fetchval=AsyncMock(return_value=0)),
            SimpleNamespace(fetchval=AsyncMock(return_value=False)),
        )
        state = dict(resolved.data["baselineVector"])
        quiet, relationships = {}, {}
        histories = {"baseline": [], "guided": []}
        for number, turn in enumerate(corpus["turns"], 1):
            if args.fixed_prior:
                state = dict(resolved.data["baselineVector"])
                quiet, relationships = {}, {}
            user, text = turn["speaker"], turn["message"]
            observation = await worker.observe(
                ChatMessageEvent(
                    username=user,
                    message=text,
                    timestamp=datetime.now(timezone.utc),
                    rank=1,
                    domain="example.test",
                    channel="fixture",
                    correlation_id=f"fixture-{repeat}-{number}",
                ),
                None,
            )
            assert observation is not None
            row = {
                "revision": 1,
                "profile": profile.model_dump_json(),
                "resolved": json.dumps(resolved.data),
                "vector": json.dumps(state),
                "sequence": number - 1,
                "axes": json.dumps(relationships.get(user, {})),
                "relationship_sequence": number - 1,
                "elapsed": 0,
            }
            prompts = {
                arm: builder.build_user_prompt(
                    user,
                    text,
                    None,
                    {
                        "current_video": {
                            "title": corpus["title"],
                            "duration": 5400,
                            "position": 1000,
                        },
                        "recent_messages": conversation_window(history, user, text),
                    },
                    trigger_result={"trigger_type": "mention", "trigger_name": "FaxHeadroom"},
                )
                for arm, history in histories.items()
            }
            guidance = ReplyGuidance.model_validate(
                await reply_context(
                    SimpleNamespace(fetchrow=AsyncMock(return_value=row)),
                    "fixture",
                    "fixture",
                    user,
                    0,
                    include_persona=True,
                )
            )
            base = builder.build_system_prompt(persona_override=profile.systemPrompt)
            if args.scores_only:
                baseline = guided = SimpleNamespace(content="")
            else:
                baseline = await generator.generate_response(
                    LLMRequest(
                        system_prompt=base,
                        user_prompt=prompts["baseline"],
                        temperature=0.8,
                        max_tokens=256,
                    )
                )
                guided = await generator.generate_response(
                    LLMRequest(
                        system_prompt="Current personality and relationship guidance\n"
                        + guidance.instructions()
                        + "\n\n"
                        + base,
                        user_prompt=prompts["guided"],
                        temperature=0.8,
                        max_tokens=256,
                    )
                )
            assert baseline is not None and guided is not None
            score = await worker._score(
                SimpleNamespace(
                    source_message_id=observation.source_message_id,
                    bot_id="fixture",
                    room_id="fixture",
                    user_id=user,
                    previous=state,
                    resolved=resolved.data,
                    relationship=relationships.get(user, {}),
                )
            )
            before = dict(state)
            recovery, quiet = recover_facets(resolved.data, state, score.facets, quiet)
            combined = {
                key: score.facets.get(key, 0) + recovery.get(key, 0)
                for key in score.facets.keys() | recovery.keys()
            }
            telemetry = evaluate_relationships(
                state, combined, resolved.relationships, resolved.data["activeFacetKeys"]
            )
            state = resolved.commit(combined, telemetry["deltas"], previous=state)
            relationships[user] = evaluate_axes(
                relationships.get(user, {}),
                score.axes,
                0,
                profile.relationshipPolicy,
            )
            result = {
                "repeat": repeat,
                "turn": number,
                "speaker": user,
                "message": text,
                "guidance": guidance.instructions(),
                "user_prompts": prompts,
                "before": before,
                "baseline": baseline.content,
                "guided": guided.content,
                "observed": score.facets,
                "reasoning": score.reasoning,
                "recovery": recovery,
                "after": state,
                "relationship": relationships[user],
            }
            output.append(result)
            args.output.write_text(json.dumps(report, indent=2) + "\n")
            print(
                json.dumps(
                    {
                        k: result[k]
                        for k in ["repeat", "turn", "guidance", "baseline", "guided", "observed"]
                    }
                ),
                flush=True,
            )
            for arm, response in (("baseline", baseline), ("guided", guided)):
                histories[arm] = conversation_window(histories[arm], user, text)
                if response.content:
                    histories[arm].append({"username": "FaxHeadroom", "message": response.content})
        worker.inputs.clear()
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        json.dumps(
            {
                "synthetic_turns": len(output),
                "facets": len(resolved.data["activeFacetKeys"]),
                "output": str(args.output),
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, choices=range(1, 11), default=1)
    parser.add_argument("--observer-model")
    parser.add_argument("--scores-only", action="store_true")
    parser.add_argument(
        "--fixed-prior",
        action="store_true",
        help="Reset vector and relationships for each scores-only sample",
    )
    logging.disable(logging.CRITICAL)
    args = parser.parse_args()
    if args.fixed_prior and not args.scores_only:
        parser.error("--fixed-prior requires --scores-only")
    asyncio.run(trial(args))
