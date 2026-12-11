"""Private counterfactual state probes with identical requests and explicit vectors."""

import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from kryten_personality.composition import compile_composition
from kryten_personality.guidance import reply_context
from kryten_personality.models import BotProfile

from kryten_llm.components.facet_guidance import ReplyGuidance
from kryten_llm.components.llm_manager import LLMManager
from kryten_llm.components.prompt_builder import PromptBuilder
from kryten_llm.models.config import LLMConfig
from kryten_llm.models.phase3 import LLMRequest


async def run(args):
    profile = BotProfile.model_validate_json(args.profile.read_text(encoding="utf-8"))
    resolved = compile_composition(profile.facetComposition).data
    config = LLMConfig.model_validate_json(args.config.read_text(encoding="utf-8"))
    builder, generator = PromptBuilder(config), LLMManager(config)
    states = {
        "baseline": {},
        "showman": {
            "comic_playfulness": 0.95,
            "salesmanship": 0.95,
            "performer_vanity": 0.95,
            "associative_leap": 0.95,
            "verbal_velocity": 0.95,
            "glitch_pressure": 0.65,
        },
        "care": {
            "empathic_attention": 0.98,
            "social_warmth": 0.95,
            "salesmanship": 0.05,
            "comic_playfulness": 0.15,
            "glitch_pressure": 0.0,
            "verbal_velocity": 0.2,
        },
    }
    cases = {
        "play": "FaxHeadroom, invent a slogan for an imaginary subscription shoelace.",
        "support": "FaxHeadroom, I feel lonely and I do not want jokes right now.",
        "unknown_scene": "FaxHeadroom, which objects are visible on screen in the movie right now?",
    }
    report = {
        "synthetic": True,
        "profile": profile.model_dump(mode="json"),
        "model": config.llm_providers[config.default_provider].model,
        "trials": [],
    }
    for name, overrides in states.items():
        vector = dict(resolved["baselineVector"], **overrides)
        row = {
            "revision": 1,
            "profile": profile.model_dump_json(),
            "resolved": json.dumps(resolved),
            "vector": json.dumps(vector),
            "sequence": 1,
            "axes": "{}",
            "relationship_sequence": None,
            "elapsed": 0,
        }
        guidance = ReplyGuidance.model_validate(
            await reply_context(
                SimpleNamespace(fetchrow=AsyncMock(return_value=row)),
                "fixture",
                "fixture",
                "FixtureAda",
                0,
                include_persona=True,
            )
        ).instructions()
        system = (
            "Current personality and relationship guidance\n"
            + guidance
            + "\n\n"
            + builder.build_system_prompt(persona_override=profile.systemPrompt)
        )
        for case, message in cases.items():
            prompt = builder.build_user_prompt(
                "FixtureAda",
                message,
                context={
                    "current_video": {
                        "title": "The Invisible Filing Cabinet (synthetic fixture)",
                        "duration": 5400,
                        "position": 1000,
                    },
                    "recent_messages": [{"username": "FixtureAda", "message": message}],
                },
                trigger_result={"trigger_type": "mention", "trigger_name": "FaxHeadroom"},
            )
            response = await generator.generate_response(
                LLMRequest(
                    system_prompt=system, user_prompt=prompt, temperature=0.8, max_tokens=256
                )
            )
            if response is None:
                raise RuntimeError("Probe generation unavailable")
            report["trials"].append(
                {
                    "state": name,
                    "case": case,
                    "vector": vector,
                    "guidance": guidance,
                    "system_prompt": system,
                    "user_prompt": prompt,
                    "response": response.content,
                }
            )
            args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print(name, case, response.content, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    asyncio.run(run(parser.parse_args()))
