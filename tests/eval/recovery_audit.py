"""Shadow audit of grounded-empty recovery on an untouched natural sample."""

from __future__ import annotations

import argparse
import asyncio
import logging
import random
from collections import Counter
from pathlib import Path
from typing import cast

import httpx

from kryten_llm.components.llm_manager import LLMManager
from kryten_llm.components.memory.chat_input import is_fact_input_noise
from kryten_llm.components.memory.grounded_extractor import (
    FactSource,
    GroundedFactExtractor,
    _Candidate,
    source_id,
)
from kryten_llm.components.memory.llm_extractor import LLMFactExtractor
from kryten_llm.components.memory.safety import is_safe_message
from kryten_llm.models.config import ExtractorConfig
from tests.eval.extraction_audit import (
    BASELINE,
    DIAGNOSTIC_BOTS,
    ENDPOINT,
    VERIFIER,
    LocalModels,
    emit,
    fetch_sample,
)
from tests.eval.fact_diagnostic import (
    TraceModel,
    read_json,
    review_windows,
    run_grounded,
    write_checkpoint,
    write_json,
    write_review,
)

SEED = 3147593
WINDOWS = 16
ADMITTED_REVIEW = 14
WITHHELD_REVIEW = 6
_VERDICTS = {"useful", "unsupported", "transient", "misattributed", "uncertain"}

EVIDENCE_HELP = (
    "Use any highlighted message in this window from the person named on the claim. "
    "The cited line is a starting point. Nearby messages can clarify what that person meant, "
    "such as which film 'it' refers to or whether they were joking. "
    "Check that the evidence supports the entire claim, including its person, timing and qualifiers."
)


async def replay(
    window: list[dict], models: LocalModels, cfg: ExtractorConfig, log: logging.Logger
) -> dict:
    kept = [
        row
        for row in window
        if not is_fact_input_noise(row["message"]) and is_safe_message(row["message"])
    ]
    focus_rows = [row for row in kept if row["eligible"]]
    if not focus_rows:
        return {"status": "empty_input", "candidates": []}
    proposals, health, _ = await run_grounded(models, kept, cfg, log)
    if not health["usable_responses"]:
        return {"status": "grounded_response_failed", "candidates": []}
    if proposals:
        return {"status": "grounded_proposed", "candidates": []}

    model = TraceModel(models, BASELINE, "facts", 1400, legacy=True)
    baseline = LLMFactExtractor(cast(LLMManager, model), cfg, logger=log)
    facts = await baseline.extract(focus_rows, "")
    if not model.valid:
        return {"status": "baseline_response_failed", "candidates": []}

    sources = {row["message_id"]: FactSource.from_message(row) for row in kept}
    focus = {row["message_id"] for row in focus_rows}
    original_indices = {row["message_id"]: j for j, row in enumerate(window)}
    proposals_for_review = []
    draft = {}
    for fact in facts:
        if fact.confidence < cfg.attribution.min_confidence or not is_safe_message(fact.summary):
            continue
        index = fact.evidence.get("index", -1)
        source = (
            sources[focus_rows[index]["message_id"]]
            if type(index) is int and 0 <= index < len(focus_rows)
            else None
        )
        if source is None or source.user != fact.target_user:
            continue
        key = len(proposals_for_review)
        draft[key] = _Candidate(
            fact.target_user,
            fact.category,
            fact.summary,
            (source, source.text),
            True,
            fact.confidence,
            fact.sentiment,
        )
        proposals_for_review.append(
            {
                "id": key,
                "user": fact.target_user,
                "claim": fact.summary,
                "source_index": original_indices[source.id],
                "admitted": False,
            }
        )

    verifier = TraceModel(models, VERIFIER, "decisions", 1800)
    worker = GroundedFactExtractor(model, cfg, verifier=verifier, logger=log)
    payload = {
        "playing_title": None,
        "rows": [
            {
                "position": original_indices[row["message_id"]],
                "message_id": row["message_id"],
                "speaker": row["username"],
                "text": row["message"],
                "eligible": row["eligible"],
                "playing_title": None,
            }
            for row in kept
        ],
    }
    decisions = await worker._review(payload, draft) if draft else {}
    if draft and not verifier.valid:
        return {"status": "verifier_response_failed", "candidates": []}
    for candidate in proposals_for_review:
        decision = decisions.get(candidate["id"], {})
        if decision.get("status") == "supported":
            proof = worker._proof(decision, candidate["user"], sources, focus)
            if proof is not None:
                source, _ = proof
                candidate["admitted"] = True
                candidate["source_index"] = original_indices[source.id]
    return {"status": "recovery_checked", "candidates": proposals_for_review}


def review_packet(sample: dict, runs: list[dict]) -> tuple[dict, dict]:
    shared = review_windows(sample)
    admitted = [(i, c) for i, run in enumerate(runs) for c in run["candidates"] if c["admitted"]]
    withheld = [
        (i, c) for i, run in enumerate(runs) for c in run["candidates"] if not c["admitted"]
    ]
    rng = random.Random(SEED + 1)
    selected = rng.sample(admitted, min(ADMITTED_REVIEW, len(admitted)))
    selected += rng.sample(withheld, min(WITHHELD_REVIEW, len(withheld)))
    rng.shuffle(selected)
    by_window: dict[int, list[dict]] = {}
    for i, candidate in selected:
        by_window.setdefault(i, []).append(candidate)

    windows = []
    manifest = {}
    for i, candidates in by_window.items():
        visible = []
        lines = {}
        private_choices = {}
        for j, c in enumerate(candidates, 1):
            ident = f"C{j:02}"
            visible.append({"id": ident, "user": c["user"], "claim": c["claim"]})
            lines[ident] = [c["source_index"]]
            private_choices[ident] = "admitted" if c["admitted"] else "withheld"
        body = {**shared[i], "facts": [], "candidates": visible}
        fingerprint = source_id(body)
        windows.append(
            {
                **body,
                "fingerprint": fingerprint,
                "source_lines": {"candidates": lines, "references": []},
            }
        )
        manifest[str(i)] = {"fingerprint": fingerprint, "candidates": private_choices}
    packet = {
        "mode": "reconciliation",
        "guide": (
            "Judge whether the conversation supports each claim as a durable memory. "
            "Use Unclear if the conversation leaves genuine ambiguity. The recovery decision is hidden."
        ),
        "evidence_help": EVIDENCE_HELP,
        "windows": windows,
    }
    return packet, {
        "population_windows": len(runs),
        "statuses": dict(Counter(run["status"] for run in runs)),
        "eligible_proposals": {"admitted": len(admitted), "withheld": len(withheld)},
        "review_sample": {
            "admitted": sum(c["admitted"] for _, c in selected),
            "withheld": sum(not c["admitted"] for _, c in selected),
        },
        "windows": manifest,
    }


async def collect(args: argparse.Namespace) -> None:
    args.windows, args.seed, args.context = WINDOWS, SEED, 6
    args.allow_pilot, args.exclude_audit, args.exclude_diagnostic = False, True, True
    args.exclude_users = DIAGNOSTIC_BOTS
    root = args.directory
    if not (root / "sample.json").exists():
        sample = await fetch_sample(args)
        root.mkdir(parents=True, exist_ok=True)
        write_checkpoint(root / "sample.json", {**sample, "fingerprint": source_id(sample)})
    else:
        sample = read_json(root / "sample.json")
    emit("holdout_frozen", windows=len(sample["windows"]), seed=SEED)

    trace_dir = root / "replays"
    trace_dir.mkdir(exist_ok=True)
    log = logging.Logger("private_recovery_holdout")
    log.addHandler(logging.NullHandler())
    cfg = ExtractorConfig(type="llm")
    async with httpx.AsyncClient(base_url=ENDPOINT, timeout=150, trust_env=False) as client:
        models = LocalModels(client, args.concurrency)

        async def one(i: int, window: list[dict]) -> dict:
            path = trace_dir / f"{i:02}.json"
            identity = source_id(window)
            if path.exists():
                value = read_json(path)
                if value["fingerprint"] != identity:
                    raise ValueError("Replay belongs to a different holdout window")
                return value
            result = await replay(window, models, cfg, log)
            write_checkpoint(path, {**result, "fingerprint": identity})
            emit("holdout_replay", window=i + 1, status=result["status"])
            return result

        runs = await asyncio.gather(*(one(i, rows) for i, rows in enumerate(sample["windows"])))

    packet, manifest = review_packet(sample, runs)
    if not (root / "manifest.json").exists():
        write_json(root / "manifest.json", manifest)
    if packet["windows"] and not (root / "review.html").exists():
        write_review(root / "review.html", packet)
    emit("review_ready", **{k: v for k, v in manifest.items() if k != "windows"})


def score(manifest: dict, labels: dict) -> dict:
    if labels.get("mode") != "reconciliation":
        raise ValueError("Expected a recovery review progress file")
    counts: dict[str, Counter] = {"admitted": Counter(), "withheld": Counter()}
    seen = set()
    completed = 0
    for result in labels["windows"]:
        index = result["w"]
        expected = manifest["windows"].get(str(index))
        if (
            type(index) is not int
            or not expected
            or index in seen
            or result["fingerprint"] != expected["fingerprint"]
        ):
            raise ValueError("Unexpected window or mismatched review packet")
        seen.add(index)
        if not result["complete"]:
            continue
        verdicts = result["verdicts"]
        if verdicts.keys() != expected["candidates"].keys() or any(
            v not in _VERDICTS for v in verdicts.values()
        ):
            raise ValueError("Each candidate needs a valid verdict")
        for ident, verdict in verdicts.items():
            counts[expected["candidates"][ident]][verdict] += 1
        completed += 1
    return {"completed_windows": completed, "reviewed": counts}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    collect_args = commands.add_parser("collect")
    collect_args.add_argument("directory", type=Path)
    collect_args.add_argument("--log", required=True)
    collect_args.add_argument("--ssh-host")
    collect_args.add_argument("--concurrency", type=int, default=4)
    score_args = commands.add_parser("score")
    score_args.add_argument("directory", type=Path)
    score_args.add_argument("labels", type=Path)
    args = parser.parse_args()
    if args.command == "collect":
        if args.concurrency < 1:
            parser.error("--concurrency must be positive")
        asyncio.run(collect(args))
    else:
        emit(
            "review_scored",
            **score(read_json(args.directory / "manifest.json"), read_json(args.labels)),
        )


if __name__ == "__main__":
    main()
