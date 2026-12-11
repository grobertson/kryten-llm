"""Private two-pass annotation and pipeline diagnosis for historical facts."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

import httpx

from kryten_llm.components.llm_manager import LLMManager
from kryten_llm.components.memory.chat_input import is_quoted_dialogue
from kryten_llm.components.memory.grounded_extractor import (
    CandidateTrace,
    GroundedFactExtractor,
    source_id,
)
from kryten_llm.components.memory.llm_extractor import LLMFactExtractor
from kryten_llm.components.memory.safety import is_safe_message
from kryten_llm.models.config import ExtractorConfig
from kryten_llm.models.phase3 import LLMRequest, LLMResponse
from tests.eval.extraction_audit import (
    BASELINE,
    DIAGNOSTIC_BOTS,
    ENDPOINT,
    VERIFIER,
    LocalModels,
    emit,
    fetch_sample,
    rows,
)
from tests.eval.grounded_audit import human_reference, label_packet

SEED = 7162049
_BASE_ARMS = ("baseline", "grounded")
_QUOTE_ARM = "grounded_no_quotes"


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def write_checkpoint(path: Path, value: dict) -> None:
    with TemporaryDirectory(dir=path.parent) as temporary:
        prepared = Path(temporary) / path.name
        write_json(prepared, value)
        try:
            path.hardlink_to(prepared)
        except FileExistsError:
            if read_json(path)["fingerprint"] != value["fingerprint"]:
                raise ValueError("Concurrent trace belongs to a different sample") from None


def write_review(path: Path, packet: dict) -> None:
    template = Path(__file__).with_name("fact_diagnostic.html").read_text(encoding="utf-8")
    # Keep user-authored strings inside the data node, including literal markup.
    encoded = json.dumps(packet, ensure_ascii=True).replace("<", "\\u003c")
    with path.open("x", encoding="utf-8") as outfile:
        outfile.write(template.replace("__KRYTEN_PACKET__", encoded))


def review_windows(sample: dict) -> dict[int, dict]:
    return {
        i: {
            "w": i,
            "rows": rows(window),
            "eligible": [j for j, row in enumerate(window) if row["eligible"]],
            "playing_title": None,
        }
        for i, window in enumerate(sample["windows"])
    }


async def make_packet(args: argparse.Namespace) -> None:
    args.windows = 12
    args.seed = SEED
    args.context = 6
    args.allow_pilot = False
    args.exclude_audit = True
    args.diagnostic = True
    args.exclude_users = DIAGNOSTIC_BOTS
    sample = await fetch_sample(args)
    shared = review_windows(sample)
    packet = {
        "mode": "reference",
        **label_packet(shared),
    }
    args.directory.mkdir(parents=True, exist_ok=False)
    # Keep sampling strata out of the annotation interface.
    write_json(args.directory / "sample.json", {"seed": SEED, **sample})
    write_review(args.directory / "annotate.html", packet)
    emit(
        "packaged",
        windows=len(shared),
        strata=dict(Counter(sample["strata"])),
        excluded=sample["excluded"],
    )


class TraceModel:
    def __init__(
        self, models: LocalModels, name: str, key: str, limit: int, *, legacy: bool = False
    ) -> None:
        self.models, self.name, self.key, self.limit = models, name, key, limit
        self.legacy = legacy
        self.valid = 0
        self.errors = Counter()

    async def generate_response(self, request: LLMRequest) -> LLMResponse | None:
        try:
            content = await self.models.complete(
                self.name,
                request.system_prompt,
                request.user_prompt,
                response_format=request.response_format,
                limit=self.limit,
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
            self.errors[type(exc).__name__] += 1
            return None
        try:
            first, last = content.index("{"), content.rindex("}")
            obj = json.loads(content[first : last + 1])
            if isinstance(obj, dict) and isinstance(obj.get(self.key), list):
                self.valid += 1
            else:
                self.errors["invalid_shape"] += 1
        except (ValueError, TypeError):
            if self.legacy and "NO FACTS" in content.upper():
                self.valid += 1
            else:
                self.errors["invalid_json"] += 1
        return LLMResponse(content, "local_audit", self.name)

    def stats(self) -> dict:
        return {"usable_responses": self.valid, "errors": dict(self.errors)}


async def run_grounded(
    models: LocalModels, window: list[dict], cfg: ExtractorConfig, log: logging.Logger
) -> tuple[list[dict], dict, dict]:
    focus = {row["message_id"] for row in window if row["eligible"]}
    proposer = TraceModel(models, BASELINE, "facts", 1800)
    verifier = TraceModel(models, VERIFIER, "decisions", 1800)
    trace: list[CandidateTrace] = []
    if focus:
        worker = GroundedFactExtractor(proposer, cfg, verifier, logger=log)
        await worker.analyze(window, focus_ids=focus, trace=trace)
    return (
        [asdict(item) for item in trace],
        {
            **proposer.stats(),
            "skipped_no_focus": not focus,
        },
        verifier.stats(),
    )


async def trace_quote_filter(args: argparse.Namespace) -> None:
    sample = read_json(args.directory / "sample.json")
    shared = review_windows(sample)
    directory = args.directory / "quote-filter"
    directory.mkdir(exist_ok=True)
    cfg = ExtractorConfig(type="llm")
    log = logging.Logger("private_quote_audit")
    log.addHandler(logging.NullHandler())
    async with httpx.AsyncClient(base_url=ENDPOINT, timeout=150, trust_env=False) as client:
        models = LocalModels(client, args.concurrency)

        async def one(i: int, window: list[dict]) -> tuple[int, bool]:
            fingerprint = source_id(shared[i])
            original = read_json(args.directory / "trace" / f"{i:02}.json")
            path = directory / f"{i:02}.json"
            if original["fingerprint"] != fingerprint:
                raise ValueError("Original trace belongs to a different sample")
            if path.exists():
                saved = read_json(path)
                if saved["fingerprint"] != fingerprint:
                    raise ValueError("Quote-filter trace belongs to a different sample")
                return len(saved["filtered_sources"]), False
            removed = {row["message_id"] for row in window if is_quoted_dialogue(row["message"])}
            if removed:
                kept = [row for row in window if row["message_id"] not in removed]
                candidates, responses, verification = await run_grounded(models, kept, cfg, log)
                emit("quote_replay", window=i + 1, filtered=len(removed), proposals=len(candidates))
            else:
                candidates = original["grounded"]
                responses = original["responses"]["grounded"]
                verification = original["responses"]["verification"]
            write_checkpoint(
                path,
                {
                    "w": i,
                    "fingerprint": fingerprint,
                    "filtered_sources": sorted(removed),
                    _QUOTE_ARM: candidates,
                    "responses": {_QUOTE_ARM: responses, "verification": verification},
                },
            )
            return len(removed), bool(removed)

        results = await asyncio.gather(*(one(i, win) for i, win in enumerate(sample["windows"])))
    emit(
        "quote_filter_summary",
        windows=len(results),
        affected=sum(bool(n) for n, _ in results),
        filtered_rows=sum(n for n, _ in results),
        replayed=sum(replayed for _, replayed in results),
    )


async def trace_sample(args: argparse.Namespace) -> None:
    sample = read_json(args.directory / "sample.json")
    shared = review_windows(sample)
    trace_dir = args.directory / "trace"
    trace_dir.mkdir(exist_ok=True)
    cfg = ExtractorConfig(type="llm")
    async with httpx.AsyncClient(base_url=ENDPOINT, timeout=150, trust_env=False) as client:
        models = LocalModels(client, args.concurrency)

        async def one(i: int, window: list[dict]) -> bool:
            path = trace_dir / f"{i:02}.json"
            fingerprint = source_id(shared[i])
            if path.exists():
                if read_json(path)["fingerprint"] != fingerprint:
                    raise ValueError("Existing trace belongs to a different sample")
                return False
            eligible = [row for row in window if row["eligible"]]
            baseline_model = TraceModel(models, BASELINE, "facts", 1400, legacy=True)
            log = logging.Logger("private_diagnostic")
            log.addHandler(logging.NullHandler())
            baseline = LLMFactExtractor(cast(LLMManager, baseline_model), cfg, logger=log)
            facts = await baseline.extract(eligible, "")
            candidate_trace, grounded_responses, verification = await run_grounded(
                models, window, cfg, log
            )
            baseline_rows = []
            users = {row["username"] for row in eligible}
            for fact in facts:
                index = fact.evidence.get("index", -1)
                source = eligible[index]["message_id"] if 0 <= index < len(eligible) else None
                safe = is_safe_message(fact.summary)
                disposition = (
                    "retained"
                    if fact.confidence >= cfg.attribution.min_confidence
                    else "confidence_cutoff"
                )
                baseline_rows.append(
                    asdict(
                        CandidateTrace(
                            fact.target_user if fact.target_user in users else "",
                            fact.summary if safe else "",
                            "legacy_parsed",
                            source,
                            outcome=disposition if safe else "discovery_rejected",
                            confidence=fact.confidence,
                        )
                    )
                )
            # An individual run can resume without touching completed windows.
            write_checkpoint(
                path,
                {
                    "w": i,
                    "fingerprint": fingerprint,
                    "baseline": baseline_rows,
                    "grounded": candidate_trace,
                    "responses": {
                        "baseline": baseline_model.stats(),
                        "grounded": grounded_responses,
                        "verification": verification,
                    },
                },
            )
            emit("traced", window=i + 1, baseline=len(baseline_rows), grounded=len(candidate_trace))
            return True

        completed = await asyncio.gather(*(one(i, win) for i, win in enumerate(sample["windows"])))
    emit("trace_summary", windows=len(completed), new=sum(completed))


def merge_candidates(trace: dict) -> tuple[list[dict], dict[str, list[tuple[str, dict]]]]:
    by_claim: dict[tuple[str, str], list[tuple[str, dict]]] = {}
    for arm in (*_BASE_ARMS, _QUOTE_ARM):
        for item in trace.get(arm, []):
            if item["user"] and item["claim"]:
                by_claim.setdefault((item["user"], item["claim"]), []).append((arm, item))
    items = list(by_claim)
    random.Random(trace["fingerprint"]).shuffle(items)
    candidates = []
    occurrences = {}
    for i, (user, claim) in enumerate(items, 1):
        key = f"C{i:02}"
        candidates.append({"id": key, "user": user, "claim": claim})
        occurrences[key] = by_claim[user, claim]
    return candidates, occurrences


def reconciliation(
    directory: Path, labels: Path, *, quote_filter: bool = False
) -> tuple[dict, dict[int, dict], dict]:
    sample = read_json(directory / "sample.json")
    shared = review_windows(sample)
    payload = read_json(labels)
    references = human_reference(payload, shared, sample["windows"])
    source_labels = {entry["w"]: entry.get("facts") or [] for entry in payload["windows"]}
    private = {}
    windows = []
    for i, facts in references.items():
        trace = read_json(directory / "trace" / f"{i:02}.json")
        if trace["fingerprint"] != source_id(shared[i]):
            raise ValueError("Trace belongs to a different sample")
        removed = []
        if quote_filter:
            variant = read_json(directory / "quote-filter" / f"{i:02}.json")
            if variant["fingerprint"] != trace["fingerprint"]:
                raise ValueError("Quote-filter trace belongs to a different sample")
            trace[_QUOTE_ARM] = variant[_QUOTE_ARM]
            trace["responses"][_QUOTE_ARM] = variant["responses"][_QUOTE_ARM]
            removed = variant["filtered_sources"]
        ref_sources = {}
        for entry in source_labels[i]:
            key = (entry["user"], entry["claim"].strip().casefold())
            ref_sources.setdefault(key, sample["windows"][i][entry["index"]]["message_id"])
        candidates, occurrences = merge_candidates(trace)
        body = {
            **shared[i],
            "facts": [{"user": user, "claim": claim} for user, claim in facts],
            "candidates": candidates,
        }
        # Evidence is display metadata. Existing review progress still matches
        # the same blinded claims and references.
        fingerprint = source_id(body)
        positions = {row["message_id"]: j for j, row in enumerate(sample["windows"][i])}
        reference_sources = [
            ref_sources.get((user, claim.strip().casefold())) for user, claim in facts
        ]
        candidate_lines = {}
        for candidate_id, variants in occurrences.items():
            cited = {
                positions[cited_source]
                for _, item in variants
                for field in ("proposed_source", "resolved_source")
                if (cited_source := item.get(field)) in positions
            }
            candidate_lines[candidate_id] = sorted(cited)
        windows.append(
            {
                **body,
                "fingerprint": fingerprint,
                "source_lines": {
                    "candidates": candidate_lines,
                    "references": [
                        positions.get(src) if src is not None else None for src in reference_sources
                    ],
                },
            }
        )
        private[i] = {
            "occurrences": occurrences,
            "responses": trace["responses"],
            "removed": removed,
            "reference_sources": reference_sources,
        }
    return (
        {
            "mode": "reconciliation",
            "guide": (
                "Judge each claim from the eligible messages. Preserve its person, timing, and qualifiers. "
                "A useful fact can stand on its own even when absent from the initial reference list. "
                "Use reference links only for full semantic coverage from one or more candidates."
            ),
            "windows": windows,
        },
        private,
        sample,
    )


def make_reconciliation(
    directory: Path, labels: Path, output: Path, *, quote_filter: bool = False
) -> None:
    packet, _, _ = reconciliation(directory, labels, quote_filter=quote_filter)
    write_review(output, packet)
    emit("reconciliation_ready", windows=len(packet["windows"]))


_STAGE_RANK = {
    "retained": 0,
    "confidence_cutoff": 1,
    "referent_unresolved": 2,
    "verification_unresolved": 3,
    "verifier_rejected": 4,
    "citation_unresolved": 5,
    "batch_cap": 6,
    "discovery_rejected": 7,
    "duplicate": 8,
    "not_proposed": 9,
}
_VERDICTS = {"useful", "unsupported", "transient", "misattributed", "uncertain"}


def links_for(text: str) -> list[set[str]]:
    return [
        {part.strip() for part in group.split("+") if part.strip()}
        for group in text.split(",")
        if group.strip()
    ]


def score_packet(packet: dict, private: dict, sample: dict, decisions: dict) -> dict:
    totals: dict[str, dict[str, Counter]] = {}
    detail = []
    useful_unlinked = []
    by_id = {window["w"]: window for window in packet["windows"]}
    seen = set()
    for result in decisions["windows"]:
        i = result["w"]
        if type(i) is not int or i not in by_id or i in seen:
            raise ValueError("Unexpected or duplicate verdict window")
        seen.add(i)
        window = by_id[i]
        if result["fingerprint"] != window["fingerprint"]:
            raise ValueError("Verdicts belong to a different reconciliation packet")
        if not result.get("complete"):
            continue
        verdicts, links = result["verdicts"], result["links"]
        users = {item["id"]: item["user"] for item in window["candidates"]}
        if verdicts.keys() != users.keys() or any(v not in _VERDICTS for v in verdicts.values()):
            raise ValueError("Every candidate needs a valid verdict")
        occurrences = private[i]["occurrences"]
        matches = []
        for j, fact in enumerate(window["facts"]):
            groups = links_for(links.get(str(j), ""))
            if any(
                not group
                or any(verdicts.get(id) != "useful" or users[id] != fact["user"] for id in group)
                for group in groups
            ):
                raise ValueError("Coverage requires suitable claims about the same speaker")
            matches.append(groups)
        stratum = sample["strata"][i]
        policies = tuple(arm for arm in (*_BASE_ARMS, _QUOTE_ARM) if arm in private[i]["responses"])
        arms = totals.setdefault(stratum, {arm: Counter() for arm in policies})
        linked = set().union(*(group for groups in matches for group in groups))
        unavailable = [
            arm
            for arm in arms
            if not (
                private[i]["responses"][arm]["usable_responses"]
                or private[i]["responses"][arm].get("skipped_no_focus")
            )
        ]
        if unavailable:
            for arm, counts in arms.items():
                counts["excluded_from_pair"] += 1
                if arm in unavailable:
                    counts["unavailable_windows"] += 1
            continue
        for arm, counts in arms.items():
            counts["windows"] += 1
            counts["references"] += len(matches)
            stages_by_id = {}
            for id, versions in occurrences.items():
                stage = min(
                    (v["outcome"] for name, v in versions if name == arm),
                    key=_STAGE_RANK.__getitem__,
                    default="not_proposed",
                )
                stages_by_id[id] = stage
                if stage == "retained":
                    counts[f"retained_{verdicts[id]}"] += 1
                    if verdicts[id] == "useful" and id not in linked:
                        counts["useful_unlinked"] += 1
                        useful_unlinked.append(
                            {"window": i + 1, "candidate": id, "arm": arm, "stratum": stratum}
                        )
                if stage in (
                    "citation_unresolved",
                    "verification_unresolved",
                    "referent_unresolved",
                ):
                    counts["pending_candidates"] += 1

            for j, groups in enumerate(matches):
                # A joint match is constrained by the least advanced part.
                stage = min(
                    (
                        max((stages_by_id[id] for id in group), key=_STAGE_RANK.__getitem__)
                        for group in groups
                    ),
                    key=_STAGE_RANK.__getitem__,
                    default="unlinked",
                )
                if (
                    stage == "not_proposed"
                    and arm == _QUOTE_ARM
                    and private[i]["reference_sources"][j] in private[i]["removed"]
                ):
                    stage = "quote_filtered"
                counts[f"reference_{stage}"] += 1
                detail.append(
                    {
                        "window": i + 1,
                        "reference": j + 1,
                        "stratum": stratum,
                        "arm": arm,
                        "stage": stage,
                    }
                )
    if not detail and not totals:
        raise ValueError("No completed reconciliation windows")
    return {"strata": totals, "references": detail, "useful_unlinked": useful_unlinked}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    sample = actions.add_parser("sample", help="Freeze a new private diagnostic packet")
    sample.add_argument("--log", required=True)
    sample.add_argument("--ssh-host")
    sample.add_argument("directory", type=Path)
    trace = actions.add_parser("trace", help="Replay extraction offline; save a private trace")
    trace.add_argument("directory", type=Path)
    trace.add_argument("--concurrency", default=4, type=int)
    trace.add_argument(
        "--quote-filter", action="store_true", help="Replay the quote-filter variant"
    )
    reconcile = actions.add_parser(
        "reconcile", help="Build the second blinded review from human labels"
    )
    report = actions.add_parser("report", help="Summarize stage losses using human verdicts")
    for action in (reconcile, report):
        action.add_argument("directory", type=Path)
        action.add_argument("--labels", required=True, type=Path)
        action.add_argument("--out", required=True, type=Path)
        action.add_argument(
            "--quote-filter", action="store_true", help="Include the quote-filter variant"
        )
    report.add_argument("--verdicts", required=True, type=Path)
    args = parser.parse_args()
    if args.action == "sample":
        asyncio.run(make_packet(args))
    elif args.action == "trace":
        if args.concurrency < 1:
            parser.error("Concurrency must be positive")
        asyncio.run(trace_quote_filter(args) if args.quote_filter else trace_sample(args))
    elif args.action == "reconcile":
        make_reconciliation(args.directory, args.labels, args.out, quote_filter=args.quote_filter)
    else:
        packet, private, sample_data = reconciliation(
            args.directory, args.labels, quote_filter=args.quote_filter
        )
        result = score_packet(packet, private, sample_data, read_json(args.verdicts))
        write_json(args.out, result)
        emit("report_saved", strata=list(result["strata"]))


if __name__ == "__main__":
    main()
