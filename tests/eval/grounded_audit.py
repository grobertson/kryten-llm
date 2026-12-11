"""Paired baseline, evidence-first, and context audit with blinded reference export."""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import traceback
from collections import Counter
from pathlib import Path

import httpx

from kryten_llm.components.memory.grounded_extractor import GroundedFactExtractor, source_id
from kryten_llm.models.config import ExtractorConfig
from kryten_llm.models.phase3 import LLMRequest, LLMResponse
from tests.eval.extraction_audit import (
    BASELINE,
    DIAGNOSTIC_BOTS,
    ENDPOINT,
    LABELS,
    REFERENCE_PROMPT,
    REVIEWER,
    RUBRIC,
    VERIFIER,
    Claim,
    LocalModels,
    adjudicate,
    candidate_rows,
    emit,
    extract,
    fetch_sample,
    object_schema,
    outcomes,
    reference_parser,
    rows,
    statistics,
)

ARMS = ("baseline", "evidence_first", "evidence_with_context")


class AuditModel:
    def __init__(self, models: LocalModels, name: str) -> None:
        self.models, self.name = models, name

    async def generate_response(self, request: LLMRequest) -> LLMResponse:
        try:
            content = await self.models.complete(
                self.name,
                request.system_prompt,
                request.user_prompt,
                limit=1800,
                response_format=request.response_format,
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
            stage = "grounded_review" if self.name == VERIFIER else "grounded_discovery"
            self.models.errors[f"{stage}:{type(exc).__name__}"] += 1
            raise
        return LLMResponse(content=content, provider_used="local", model_used=self.name)


def label_packet(shared: dict[int, dict]) -> dict:
    return {
        "guide": (
            "Record every eligible, durable self-disclosure independently. Preserve qualifiers. "
            "Ignore dialogue, jokes, momentary activities, game balances, and uncertain claims. "
            "Use surrounding rows only to clarify an eligible row. For every completed window, "
            "set facts to a list of objects with user, index, quote, and claim. An empty list "
            "marks a reviewed window with no eligible facts. null means unreviewed."
        ),
        "windows": [{**w, "fingerprint": source_id(w), "facts": None} for w in shared.values()],
    }


def human_reference(
    document: dict, shared: dict[int, dict], windows: list[list[dict]]
) -> dict[int, list]:
    review: dict[int, list] = {}
    stats: Counter = Counter()
    parse = reference_parser(windows, stats)
    for item in document["windows"]:
        if item["facts"] is None:
            continue
        i = item["w"]
        if type(i) is not int or i not in shared or i in review:
            raise ValueError("Unrecognized or duplicate human annotation window")
        if source_id(shared[i]) != item.get("fingerprint"):
            raise ValueError("Human annotations belong to a different sample")
        review[i] = parse(i, item)
    if stats:
        raise ValueError("A human annotation lacks an exact quote from an eligible source")
    if not review:
        raise ValueError("Human file has no completed windows")
    return review


async def grounded(
    models: LocalModels,
    windows: list[list[dict]],
    cfg: ExtractorConfig,
    titles: dict[int, str],
    use_context: bool,
) -> list[list[Claim]]:
    worker = GroundedFactExtractor(AuditModel(models, BASELINE), cfg, AuditModel(models, VERIFIER))
    stats: Counter[str] = Counter()
    policy = ARMS[2 if use_context else 1]

    async def one(i: int, window: list[dict]) -> list[Claim]:
        focus = {row["message_id"] for row in window if row["eligible"]}
        eligible = [row for row in window if row["eligible"]]
        result = await worker.analyze(
            window if use_context else eligible,
            focus_ids=focus,
            media_context=titles.get(i) if use_context else None,
        )
        index = {row["message_id"]: j for j, row in enumerate(window)}
        stats["windows"] += 1
        stats["pending"] += len(result.pending)
        stats["accepted_before_threshold"] += len(result.facts)
        if stats["windows"] % 12 == 0 or stats["windows"] == len(windows):
            emit(policy, **stats)
        return [
            Claim(f.target_user, f.summary, index[f.evidence["message_id"]], f.confidence)
            for f in result.facts
        ]

    return await asyncio.gather(*(one(i, window) for i, window in enumerate(windows)))


def selection(
    batches: dict[str, list[list[Claim]]],
    cutoff: float,
    count: int,
) -> tuple[list[list[Claim]], dict[str, list[set[int]]]]:
    claims: list[list[Claim]] = []
    selected: dict[str, list[set[int]]] = {arm: [] for arm in batches}
    for i in range(count):
        merged: dict[tuple[str, str, int], int] = {}
        predicted: list[Claim] = []
        for arm, windows in batches.items():
            keep: set[int] = set()
            for fact in windows[i]:
                if fact.confidence < cutoff:
                    continue
                key = (fact.target, fact.summary, fact.index)
                if key not in merged:
                    merged[key] = len(predicted)
                    predicted.append(fact)
                keep.add(merged[key])
            selected[arm].append(keep)
        claims.append(predicted)
    return claims, selected


_SINGLE_GRADE = (
    RUBRIC
    + """
Grade this one window. Its eligible rows must establish a claim. Context rows and the verified
playing title can clarify meaning. Assign all named candidates a retention verdict.
Use ok for supported, correctly attributed, durable facts. Use unsupported for invention or lost
qualifiers, transient for temporary activity, misattributed for the wrong person or fictional
dialogue, ambiguous for irreducible uncertainty.
For each reference, return a list of candidate groups that fully recover it. A group can contain
one candidate or several complementary candidates. Use [] if the reference is missed.
Use the exact provided candidate and reference keys. Output one JSON object with retention and coverage.
"""
)


def grade_format(ids: set[int], ref_count: int) -> dict:
    names = [f"c{i}" for i in sorted(ids)]
    group = {"type": "array", "items": {"type": "string", "enum": names}}
    options = {"type": "array", "items": group}
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "paired_fact_grades",
            "strict": True,
            "schema": object_schema(
                retention=object_schema(
                    **{name: {"type": "string", "enum": sorted(LABELS)} for name in names}
                ),
                coverage=object_schema(**{f"r{i}": options for i in range(ref_count)}),
            ),
        },
    }


def parse_grade(result: dict, ids: set[int], references: list, claims: list[Claim]) -> tuple:
    retention = result["retention"]
    coverage = result["coverage"]
    if not isinstance(retention, dict) or set(retention) != {f"c{i}" for i in ids}:
        raise ValueError("Grade omitted a candidate")
    if not isinstance(coverage, dict) or set(coverage) != {f"r{i}" for i in range(len(references))}:
        raise ValueError("Grade omitted a reference")
    names = {f"c{i}": i for i in ids}
    grades = {i: (retention[name], set()) for name, i in names.items()}
    if any(label not in LABELS for label, _ in grades.values()):
        raise ValueError("Unknown verdict")
    joint = []
    for j, (user, _) in enumerate(references):
        combinations = coverage[f"r{j}"]
        if not isinstance(combinations, list):
            raise ValueError("Invalid reference coverage")
        for group in combinations:
            if not isinstance(group, list) or not group or any(name not in names for name in group):
                continue
            covering = {names[name] for name in group}
            if any(grades[i][0] != "ok" or claims[i].target != user for i in covering):
                continue
            if len(covering) == 1:
                grades[next(iter(covering))][1].add(j)
            else:
                joint.append((j, covering))
    return grades, joint


async def grade_windows(
    models: LocalModels,
    shared: dict[int, dict],
    references: dict[int, list],
    claims: list[list[Claim]],
    ids: list[set[int]],
) -> dict[int, tuple]:
    completed = 0

    async def run(i: int, refs: list) -> tuple[int, tuple | None]:
        nonlocal completed
        if not ids[i]:
            return i, ({}, [])
        payload = {
            **shared[i],
            "references": {f"r{j}": [user, claim] for j, (user, claim) in enumerate(refs)},
            "candidates": {
                f"c{j}": [user, index, claim]
                for j, user, index, claim in candidate_rows(claims[i], ids[i])
            },
        }
        contract = grade_format(ids[i], len(refs))
        for attempt in range(2):
            prompt = _SINGLE_GRADE
            if attempt:
                prompt += " Use this response shape exactly. " + json.dumps(
                    contract["json_schema"]["schema"]
                )
            try:
                reply = await models.json_response(REVIEWER, prompt, [payload], 2000, contract)
                result = parse_grade(reply, ids[i], refs, claims[i])
                completed += 1
                if completed % 4 == 0:
                    emit(
                        "grading",
                        windows=completed,
                        total=len(references),
                        errors=dict(models.errors),
                    )
                return i, result
            except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
                models.errors[f"grading:{type(exc).__name__}"] += 1
        return i, None

    answers = await asyncio.gather(*(run(i, refs) for i, refs in references.items()))
    return {i: result for i, result in answers if result is not None}


async def run(args: argparse.Namespace) -> None:
    sample = await fetch_sample(args)
    windows = sample["windows"]
    count = len(windows)
    titles = (
        {int(i): value for i, value in json.loads(args.playing_titles.read_text("utf-8")).items()}
        if args.playing_titles
        else {}
    )
    shared = {
        i: {
            "w": i,
            "rows": rows(window),
            "eligible": [j for j, row in enumerate(window) if row["eligible"]],
            "playing_title": titles.get(i),
        }
        for i, window in enumerate(windows)
    }
    if args.label_packet:
        ids = sorted(
            random.Random(args.seed + 2).sample(list(shared), min(count, args.label_windows))
        )
        with args.label_packet.open("x", encoding="utf-8") as out:
            json.dump(label_packet({i: shared[i] for i in ids}), out, ensure_ascii=False, indent=2)
        emit("label_packet", windows=len(ids))
        return
    human = (
        human_reference(json.loads(args.human_labels.read_text("utf-8")), shared, windows)
        if args.human_labels
        else None
    )
    emit(
        "sample",
        windows=count,
        focus_messages=sum(len(w["eligible"]) for w in shared.values()),
        surrounding_rows_per_side=args.context,
        playing_titles=len(titles),
        seed=args.seed,
        population=sample["population"],
        speakers=sample["speakers"],
    )
    async with httpx.AsyncClient(base_url=ENDPOINT, timeout=150, trust_env=False) as client:
        models = LocalModels(client, args.concurrency)
        cfg = ExtractorConfig(type="llm")
        focus_windows = [[row for row in window if row["eligible"]] for window in windows]
        original = await extract(models, focus_windows, cfg)
        baseline = [
            [
                Claim(
                    c.target,
                    c.summary,
                    indices[c.index] if 0 <= c.index < len(indices) else -1,
                    c.confidence,
                )
                for c in batch
            ]
            for batch, indices in zip(original, (w["eligible"] for w in shared.values()))
        ]
        focus = await grounded(models, windows, cfg, titles, False)
        extended = await grounded(models, windows, cfg, titles, True)
        combined, selected = selection(
            dict(zip(ARMS, (baseline, focus, extended))), cfg.attribution.min_confidence, count
        )
        grade_ids = [{j for j in range(len(batch))} for batch in combined]
        stats: Counter = Counter()
        refs = await adjudicate(
            models,
            "reference",
            REVIEWER,
            REFERENCE_PROMPT,
            shared,
            reference_parser(windows, stats),
            batch_size=args.batch_size,
            limit=4800,
        )
        emit(
            "reference_summary",
            windows=len(refs),
            facts=sum(map(len, refs.values())),
            errors=dict(models.errors),
            **stats,
        )
        for ref_kind, reference in (("model", refs), ("human", human)):
            if reference is None:
                continue
            grades = await grade_windows(models, shared, reference, combined, grade_ids)
            if not grades:
                raise ValueError("No usable grades")
            pairs, labels = outcomes(reference, grades, selected)
            emit(
                "results",
                reference_source=ref_kind,
                graded=len(grades),
                omitted=sorted(
                    (set(range(count)) if ref_kind == "model" else reference.keys()) - grades.keys()
                ),
                metrics=statistics(pairs, args.seed + 1, ARMS),
                context_vs_focus_only=statistics(
                    [pair[1:] for pair in pairs], args.seed + 1, ARMS[1:]
                )[ARMS[2]],
                labels=labels,
                errors=dict(models.errors),
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True)
    parser.add_argument("--ssh-host")
    parser.add_argument("--windows", type=int, default=48)
    parser.add_argument("--seed", type=int, default=1678349)
    parser.add_argument("--context", type=int, default=6, help="Context rows per side")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=3)
    parser.add_argument(
        "--include-earlier", action="store_true", help="Allow prior samples in synthetic fixtures"
    )
    parser.add_argument(
        "--playing-titles",
        type=Path,
        help="Optional JSON map of window IDs to verified playing titles",
    )
    parser.add_argument("--label-windows", type=int, default=12)
    annotations = parser.add_mutually_exclusive_group()
    annotations.add_argument(
        "--label-packet", type=Path, help="Explicitly export a private pseudonymized label packet"
    )
    annotations.add_argument(
        "--human-labels", type=Path, help="Add separately scored human annotations"
    )
    parser.add_argument(
        "--fresh-holdout",
        action="store_true",
        help="Use cleaned windows disjoint from the earlier runs and diagnostic sample",
    )
    args = parser.parse_args()
    if min(args.windows, args.context, args.concurrency, args.batch_size, args.label_windows) < 1:
        parser.error("Window count, context, concurrency, and batch size must be positive")
    if args.fresh_holdout and args.include_earlier:
        parser.error("--fresh-holdout and --include-earlier are mutually exclusive")
    args.exclude_diagnostic = args.fresh_holdout
    args.exclude_users = DIAGNOSTIC_BOTS if args.fresh_holdout else ()
    args.allow_pilot = args.include_earlier
    args.exclude_audit = not args.include_earlier
    try:
        asyncio.run(run(args))
    except (OSError, ValueError, TypeError, KeyError, TimeoutError) as exc:
        site = traceback.extract_tb(exc.__traceback__)[-1]
        print(
            f"Grounded audit stopped ({type(exc).__name__}, {Path(site.filename).name}:{site.lineno})",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
