from __future__ import annotations

import json

import pytest

from kryten_llm.components.memory.fact_review import FactReviewQueue
from kryten_llm.components.memory.grounded_extractor import (
    FactSource,
    GroundedFactExtractor,
    PendingFact,
)
from kryten_llm.models.config import ExtractorConfig
from kryten_llm.models.phase3 import LLMResponse


class ScriptedModel:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    async def generate_response(self, request):
        self.requests.append(json.loads(request.user_prompt))
        payload = next(self.responses)
        return LLMResponse(json.dumps(payload), "fixture", "fixture") if payload else None


def row(id, user, message, **extra):
    return {"message_id": id, "username": user, "message": message, **extra}


def claim(message_id, quote, user, claim, **extra):
    return {
        "message_id": message_id,
        "quote": quote,
        "user": user,
        "claim": claim,
        "category": "preference",
        "confidence": 0.85,
        "sentiment": 0.7,
        "needs_review": False,
        **extra,
    }


async def test_direct_discovery_uses_actual_speaker_and_avoids_a_verifier_call():
    discovery = ScriptedModel(
        {
            "facts": [
                claim("m2", "collect jazz records", "Ada", "Collects jazz records"),
            ]
        }
    )
    verifier = ScriptedModel()
    extractor = GroundedFactExtractor(discovery, ExtractorConfig(type="llm"), verifier)
    result = await extractor.analyze(
        [
            row("m1", "Bo", "Do you collect anything?"),
            row("m2", "Ada", "I collect jazz records.", media_title="Blue Note"),
        ],
        focus_ids={"m2"},
    )
    assert len(result.facts) == 1
    assert result.facts[0].evidence["message_id"] == "m2"
    assert result.facts[0].evidence["quote"] == "collect jazz records"
    assert result.facts[0].confidence == 0.85
    assert not result.pending
    assert not verifier.requests
    (eligible,) = discovery.requests[0]["rows"]
    assert eligible["eligible"] and eligible["position"] == 1
    assert eligible["playing_title"] == "Blue Note"


async def test_one_review_repairs_citation_and_checks_negation():
    discovery = ScriptedModel(
        {
            "facts": [
                claim("film", "prefer subtitles", "Ada", "Prefers subtitles"),
                claim("negation", "don't collect records anymore", "Ada", "Still collects records"),
            ]
        }
    )
    verifier = ScriptedModel(
        {
            "decisions": [
                {"id": 0, "status": "supported", "message_id": "real", "quote": "prefer subtitles"},
                {"id": 1, "status": "rejected", "message_id": "", "quote": ""},
            ]
        }
    )
    extractor = GroundedFactExtractor(discovery, ExtractorConfig(type="llm"), verifier)
    result = await extractor.analyze(
        [
            row("film", "Bo", 'The character says "I prefer subtitles."'),
            row("real", "Ada", "I really prefer subtitles."),
            row("negation", "Ada", "I don't collect records anymore."),
        ],
        focus_ids={"real", "negation"},
    )
    assert [f.summary for f in result.facts] == ["Prefers subtitles"]
    assert result.facts[0].evidence["message_id"] == "real"
    assert len(verifier.requests) == 1
    assert [c["id"] for c in verifier.requests[0]["candidates"]] == [0, 1]


@pytest.mark.parametrize(
    "verdict",
    [
        None,
        {
            "decisions": [
                {"id": 0, "status": "supported", "message_id": "earlier", "quote": "collect films"}
            ]
        },
        {
            "decisions": [
                {"id": 0, "status": "supported", "message_id": "focus", "quote": "invented"}
            ]
        },
    ],
)
async def test_context_only_or_missing_evidence_leaves_reviewable_draft(verdict):
    discovery = ScriptedModel(
        {
            "facts": [
                claim("earlier", "collect films", "Ada", "Collects films"),
            ]
        }
    )
    verifier = ScriptedModel(verdict)
    extractor = GroundedFactExtractor(discovery, ExtractorConfig(type="llm"), verifier)
    result = await extractor.analyze(
        [row("earlier", "Ada", "I collect films."), row("focus", "Ada", "I like this movie.")],
        focus_ids={"focus"},
        media_context="An Invented Film",
    )
    assert not result.facts
    assert len(result.pending) == 1
    assert result.pending[0].reason == "citation_unresolved"
    assert [s.id for s in result.pending[0].sources] == ["focus"]
    assert discovery.requests[0]["playing_title"] == "An Invented Film"


async def test_review_survives_reopen_and_requires_exact_source(tmp_path):
    file = str(tmp_path / "review.sqlite3")
    inbox = FactReviewQueue(file, 1)
    draft = PendingFact(
        "Ada",
        "habit",
        "Collects records",
        "citation_unresolved",
        (FactSource("m", "Ada", "I collect jazz records."),),
    )
    await inbox.enqueue([draft], await inbox.snapshot(["Ada"]))
    reopened = FactReviewQueue(file, 1)
    assert (await reopened.list("ADA"))[0]["id"] == draft.id
    approvals = []

    async def persist(fact):
        approvals.append(fact)
        return True

    with pytest.raises(ValueError, match="exact quote"):
        await reopened.approve(draft.id, "m", "collects jazz", None, persist)
    assert (await reopened.list("Ada"))[0]["id"] == draft.id
    assert await reopened.approve(
        draft.id, "m", "collect jazz records", "Collects jazz records", persist
    )
    await reopened.enqueue([draft], await reopened.snapshot(["Ada"]))
    assert not await reopened.list("Ada")
    assert not await reopened.approve(draft.id, "m", "collect jazz records", None, persist)
    assert len(approvals) == 1
    assert approvals[0].evidence["message_id"] == "m"


async def test_erasure_fences_late_review_candidates(tmp_path):
    inbox = FactReviewQueue(str(tmp_path / "review.sqlite3"), 1)
    draft = PendingFact(
        "Ada",
        "habit",
        "Collects records",
        "citation_unresolved",
        (FactSource("m", "Ada", "I collect records."),),
    )
    stale = await inbox.snapshot(["Ada"])
    await inbox.enqueue([draft], stale)
    await inbox.forget("ada")
    await inbox.enqueue([draft], stale)
    assert not await inbox.list("Ada")


async def test_normal_provider_path_persists_exact_proof_and_separates_pending(tmp_path):
    from types import SimpleNamespace

    from kryten_llm.components.context.providers.long_term_memory import LongTermMemoryProvider
    from tests.eval.harness import FakeEmbedder, FakeStore

    discovery = ScriptedModel(
        {
            "facts": [
                claim("focus", "collect jazz records", "Ada", "Collects jazz records"),
                claim("earlier", "play piano", "Ada", "Plays piano"),
            ]
        }
    )
    verifier = ScriptedModel(
        {
            "decisions": [
                {"id": 1, "status": "uncertain", "message_id": "", "quote": ""},
            ]
        }
    )
    cfg = ExtractorConfig(
        type="llm", grounded={"enabled": True, "review_path": str(tmp_path / "review.sqlite3")}
    )
    extractor = GroundedFactExtractor(discovery, cfg, verifier)
    store = FakeStore()
    provider = LongTermMemoryProvider(
        FakeEmbedder(),
        store,
        extractor,
        extractor_cfg=cfg,
        context_manager=SimpleNamespace(current_video=SimpleNamespace(title="A Fictional Film")),
    )
    window = [
        row("earlier", "Ada", "I play piano."),
        row("focus", "Ada", "I collect jazz records.", media_title="A Fictional Film"),
    ]

    await provider._run_batch("Ada", window, focus_ids={"focus"})

    stored = await store.get_all({"user": "Ada"})
    assert len(stored) == 1
    assert stored[0]["metadata"]["evidence_message_id"] == "focus"
    assert stored[0]["metadata"]["evidence_quote"] == "collect jazz records"
    assert provider.fact_review is not None
    assert (await provider.fact_review.list("Ada"))[0]["claim"] == "Plays piano"
    await provider.forget_user("Ada")
    assert not await provider.fact_review.list("Ada")


async def test_forgotten_live_batch_cannot_repopulate_fact_store(tmp_path):
    import asyncio

    from kryten_llm.components.context.providers.long_term_memory import LongTermMemoryProvider
    from tests.eval.harness import FakeEmbedder, FakeStore

    started = asyncio.Event()
    allow_completion = asyncio.Event()

    class PausedModel:
        async def generate_response(self, request):
            started.set()
            await allow_completion.wait()
            answer = {"facts": [claim("live", "collect records", "Ada", "Collects records")]}
            return LLMResponse(json.dumps(answer), "fixture", "fixture")

    cfg = ExtractorConfig(
        type="llm",
        grounded={
            "enabled": True,
            "review_path": str(tmp_path / "review.sqlite3"),
        },
    )
    extractor = GroundedFactExtractor(PausedModel(), cfg)
    store = FakeStore()
    provider = LongTermMemoryProvider(FakeEmbedder(), store, extractor, extractor_cfg=cfg)
    window = [row("live", "Ada", "I collect records.")]

    batch = asyncio.create_task(
        provider._run_batch("Ada", window, focus_ids={"live"}, generation=0)
    )
    await started.wait()
    await provider.forget_user("Ada")
    allow_completion.set()
    await batch

    assert not await store.get_all({"user": "Ada"})
    assert provider.fact_review is not None
    assert not await provider.fact_review.list("Ada")


async def test_generic_media_claim_waits_for_a_resolved_referent():
    discovery = ScriptedModel(
        {
            "facts": [
                claim("m1", "love this movie", "Ada", "Loves the movie"),
            ]
        }
    )
    reviewer = ScriptedModel(
        {
            "decisions": [
                {"id": 0, "status": "supported", "message_id": "m1", "quote": "love this movie"},
            ]
        }
    )
    extractor = GroundedFactExtractor(discovery, ExtractorConfig(type="llm"), reviewer)

    result = await extractor.analyze([row("m1", "Ada", "I love this movie.")])

    assert not result.facts
    assert [item.reason for item in result.pending] == ["referent_unresolved"]


async def test_context_supplements_clear_candidates_without_replacing_them():
    discovery = ScriptedModel(
        {"facts": [claim("m2", "collect jazz records", "Ada", "Collects jazz records")]},
        {"facts": [claim("m2", "love this movie", "Ada", "Loves Deep Harbor", needs_review=True)]},
    )
    verifier = ScriptedModel(
        {
            "decisions": [
                {
                    "id": 0,
                    "status": "supported",
                    "message_id": "m2",
                    "quote": "collect jazz records",
                },
                {"id": 1, "status": "supported", "message_id": "m2", "quote": "love this movie"},
            ]
        }
    )
    extractor = GroundedFactExtractor(discovery, ExtractorConfig(type="llm"), verifier)

    result = await extractor.analyze(
        [
            row("m1", "Bo", "Deep Harbor was the first film this afternoon."),
            row("m2", "Ada", "I collect jazz records. And I love this movie."),
        ],
        focus_ids={"m2"},
    )

    assert [fact.summary for fact in result.facts] == ["Collects jazz records", "Loves Deep Harbor"]
    assert [entry["message_id"] for entry in discovery.requests[1]["rows"]] == ["m2"]
    assert [entry["message_id"] for entry in discovery.requests[1]["context_rows"]] == ["m1"]
    assert not discovery.requests[1]["context_rows"][0]["eligible"]


async def test_trace_reports_repair_and_cutoff_without_changing_facts():
    from kryten_llm.components.memory.grounded_extractor import CandidateTrace

    answer = {
        "facts": [
            claim("other", "prefer subtitles", "Ada", "Prefers subtitles"),
            claim("direct", "collect jazz records", "Ada", "Collects jazz records", confidence=0.3),
        ]
    }
    decisions = {
        "decisions": [
            {"id": 0, "status": "supported", "message_id": "repaired", "quote": "prefer subtitles"},
        ]
    }
    window = [
        row("other", "Bo", "I prefer subtitles."),
        row("repaired", "Ada", "I prefer subtitles."),
        row("direct", "Ada", "I collect jazz records."),
    ]
    cfg = ExtractorConfig(type="llm")
    trace: list[CandidateTrace] = []
    with_trace = await GroundedFactExtractor(
        ScriptedModel(answer),
        cfg,
        ScriptedModel(decisions),
    ).analyze(window, trace=trace)
    without_trace = await GroundedFactExtractor(
        ScriptedModel(answer),
        cfg,
        ScriptedModel(decisions),
    ).analyze(window)

    assert with_trace == without_trace
    assert [(item.citation_issue, item.review, item.outcome) for item in trace] == [
        ("wrong_speaker", "supported", "retained"),
        (None, "not_requested", "confidence_cutoff"),
    ]
    assert trace[0].resolved_source == "repaired"


async def test_chat_noise_and_excluded_bots_never_enter_live_extraction():
    from kryten_llm.components.context.providers.long_term_memory import LongTermMemoryProvider
    from tests.eval.harness import FakeEmbedder, FakeStore

    cfg = ExtractorConfig(type="llm", heuristic_pregate=False)
    worker = GroundedFactExtractor(ScriptedModel(), cfg)
    provider = LongTermMemoryProvider(
        FakeEmbedder(),
        FakeStore(),
        worker,
        extractor_cfg=cfg,
        observe_exclude_users=["ZcoinBank", "VHSOracle"],
    )
    await provider.observe("zcoinbank", "Ada made off with the loot.")
    await provider.observe("VHSORACLE", "We are watching this film.")
    await provider.observe("Ada", " JOIN ")
    await provider.observe("Ada", "“I own the moon!” lol", source_id="quote")
    await provider.observe("Ada", "I joined the community orchestra.", source_id="real")
    provider._cancel_idle("Ada")

    assert [item["message_id"] for item in provider._recent] == ["real"]
    assert [item["message_id"] for item in provider._batches["Ada"]] == ["real"]


@pytest.mark.parametrize("discovery_result", [None, {"facts": [False]}, {"facts": [{"user": "Bo"}]}])
async def test_fallback_requires_a_usable_pass_with_zero_proposals(discovery_result):
    from unittest.mock import AsyncMock

    recovery = AsyncMock()
    discovery = ScriptedModel(discovery_result, discovery_result)
    extractor = GroundedFactExtractor(
        discovery, ExtractorConfig(type="llm"), recovery=recovery
    )
    result = await extractor.analyze(
        [row("test", "Ada", "I collect records.")], allow_recovery=True
    )

    assert not result.facts and not result.pending
    recovery.extract.assert_not_awaited()


async def test_zero_proposal_recovery_queues_only_exact_supported_drafts(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from kryten_llm.components.context.providers.long_term_memory import LongTermMemoryProvider
    from kryten_llm.components.memory.extractor import ExtractedFact

    focus = [row("spoken", "Ada", "I collect jazz records.")]
    recovery = AsyncMock()
    recovery.extract.return_value = [
        ExtractedFact("Bo", "habit", "Collects jazz records", 0.9, 0.5, {"index": 0}),
        ExtractedFact("Ada", "habit", "Collects jazz records", 0.9, 0.5, {"index": 0}),
        ExtractedFact("Ada", "habit", "Collects blues records", 0.9, 0.5, {"index": 0}),
    ]
    discovery = ScriptedModel({"facts": []}, {"facts": []})
    verifier = ScriptedModel(
        {
            "decisions": [
                {"id": 0, "status": "supported", "message_id": "spoken", "quote": "collect jazz records"},
                {"id": 1, "status": "supported", "message_id": "spoken", "quote": "collect blues records"},
            ]
        }
    )
    extractor = GroundedFactExtractor(
        discovery, ExtractorConfig(type="llm"), verifier, recovery=recovery,
    )
    queue = FactReviewQueue(str(tmp_path / "drafts.sqlite3"), 1)
    provider = SimpleNamespace(_extractor=extractor, fact_review=queue)
    extract = LongTermMemoryProvider.extract_for_memory

    assert not await extract(provider, focus, "Ada", dry_run=True)
    assert not await queue.list("Ada")
    recovery.extract.assert_not_awaited()

    assert not await extract(provider, focus, "Ada")
    recovery.extract.assert_awaited_once()
    (item,) = await queue.list("Ada")
    assert item["reason"] == "recovery_review_required"
    assert item["claim"] == "Collects jazz records"
    assert item["suggested_quote"] == "collect jazz records"
    assert item["sources"][0]["id"] == "spoken"
    assert not await queue.list("Bo")

