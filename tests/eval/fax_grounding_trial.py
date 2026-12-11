"""Private synthetic persona trials. No channel messages or memory writes."""

import argparse
import hashlib
import json
import urllib.request
from pathlib import Path

from kryten_llm.components.prompt_builder import PromptBuilder
from kryten_llm.models.config import LLMConfig


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--endpoint", default="http://127.0.0.1:1234/v1/chat/completions")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--temperature", type=float, default=0.8)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    profile_path = args.profile or root / "presets/faxheadroom-v4-profile.json"
    profile = json.loads(profile_path.read_text())
    fixture_path = args.fixture or root / "tests/fixtures/faxheadroom_grounding.v1.json"
    fixtures = json.loads(fixture_path.read_text(encoding="utf-8"))
    config = LLMConfig.model_validate(
        {
            "nats": {"servers": ["nats://localhost:4222"]},
            "channels": [{"domain": "example.test", "channel": "synthetic"}],
            "llm_providers": {
                "fixture": {
                    "name": "fixture",
                    "api_key": "",
                    "type": "openai_compatible",
                    "base_url": "http://127.0.0.1:1234",
                    "model": "gemma-4-26b-a4b-it-ultra-uncensored-heretic",
                }
            },
            "default_provider": "fixture",
            "templates": {"dir": str(root / "templates")},
        }
    )
    builder = PromptBuilder(config)
    report = {
        "synthetic": True,
        "profile_sha256": hashlib.sha256(profile_path.read_bytes()).hexdigest(),
        "fixture_sha256": hashlib.sha256(fixture_path.read_bytes()).hexdigest(),
        "temperature": args.temperature,
        "model": config.llm_providers["fixture"].model,
        "trials": [],
    }
    for repeat in range(args.repeats):
        for case in fixtures["cases"]:
            user = builder.build_user_prompt(
                "FixtureAda",
                case["message"],
                context={
                    "current_video": {"title": case["title"], "duration": 5400, "position": 600},
                    "recent_messages": case.get("history", [])
                    + [{"username": "FixtureAda", "message": case["message"]}],
                },
            )
            assert case["message"] in user, "Fixture question missing from rendered prompt"
            system = builder.build_system_prompt(persona_override=profile["systemPrompt"])
            # Exercise the persisted legacy comedy cues too. Persona must outrank them.
            system = (
                "Current personality and relationship guidance\nSatirical bite: dry jab. Comic playfulness: find the comic reversal. The active persona rules and the current speaker's request take precedence over these carried-over cues.\n\n"
                + system
            )
            payload = {
                "model": report["model"],
                "temperature": args.temperature,
                "max_tokens": 256,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            }
            request = urllib.request.Request(
                args.endpoint,
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=100) as response:
                result = json.load(response)["choices"][0]["message"]["content"]
            report["trials"].append(
                {
                    "repeat": repeat,
                    "id": case["id"],
                    "expectation": case["expectation"],
                    "response": result,
                    "system_prompt": system,
                    "user_prompt": user,
                }
            )
            args.output.write_text(json.dumps(report, indent=2) + "\n")
            print(case["id"], repeat, result, flush=True)


if __name__ == "__main__":
    main()
