"""Synthetic coverage for the private fact-diagnostic workflow."""

from __future__ import annotations

from collections import Counter

import pytest

from kryten_llm.components.memory.chat_input import is_game_command
from tests.eval.extraction_audit import DIAGNOSTIC_BOTS, sample_log
from tests.eval.fact_diagnostic import (
    merge_candidates,
    score_packet,
    write_checkpoint,
    write_review,
)


@pytest.mark.parametrize(
    ("line", "excluded"),
    [
        (" JOIN ", True),
        ("join 50", True),
        ("!heist join", True),
        ("!race 100 yellow", True),
        ("I joined a jazz group.", False),
        ("Joining a choir was my first hobby.", False),
        ("Join the choir for practice.", False),
        ("!racer is my favorite handle", False),
    ],
)
def test_game_input_uses_command_boundaries(line: str, excluded: bool) -> None:
    assert is_game_command(line) is excluded


def test_log_filters_bots_before_aliasing_and_preserves_the_holdout(tmp_path) -> None:
    log = tmp_path / "synthetic.log"
    scenarios = (
        '"I collect vinyl."',
        "My sister loves brass bands.",
        "I never watch this film dubbed.",
        "I love this movie.",
    )
    log.write_text(
        "".join(
            f"12:00:01 <OriginalUser>: {scenarios[i % 4]} row={i}\n"
            "12:00:01 <OriginalUser>: JOIN\n"
            "12:00:01 <ZcoinBank>: fictional heist dialogue\n"
            "12:00:01 <vHSORACLE>: fictional media commentary\n"
            for i in range(6000)
        ),
        encoding="utf-8",
    )
    diagnostic = sample_log(str(log), 12, 8, 7162049, True, 6, True, True, False, DIAGNOSTIC_BOTS)
    holdout = sample_log(str(log), 16, 8, 599, True, 6, True, False, True, DIAGNOSTIC_BOTS)

    def identifiers(sample):
        messages = [row for window in sample["windows"] for row in window]
        assert all(row["username"] == "U001" and "row=" in row["message"] for row in messages)
        assert all(
            len(window) == 20 and sum(r["eligible"] for r in window) == 8
            for window in sample["windows"]
        )
        return {r["message"].rsplit("row=", 1)[1] for r in messages}

    assert diagnostic["population"] == 6000
    assert diagnostic["excluded"] == {"bot_rows": 12000, "game_commands": 6000}
    assert Counter(diagnostic["strata"]) == {
        "natural": 12,
        "quotation": 3,
        "relatives": 3,
        "negation": 3,
        "references": 3,
    }
    assert identifiers(diagnostic).isdisjoint(identifiers(holdout))


def test_review_packet_escapes_transcript_markup(tmp_path) -> None:
    target = tmp_path / "review.html"
    write_review(target, {"windows": [{"value": "</script><b>example</b>"}]})
    document = target.read_text("utf-8")
    assert "__KRYTEN_PACKET__" not in document
    assert "\\u003c/script>\\u003cb>" in document
    assert "</script><b>example</b>" not in document


def test_trace_checkpoints_preserve_completed_windows(tmp_path) -> None:
    path = tmp_path / "trace.json"
    write_checkpoint(path, {"fingerprint": "one", "value": 1})
    write_checkpoint(path, {"fingerprint": "one", "value": 2})
    assert '"value": 1' in path.read_text("utf-8")
    with pytest.raises(ValueError, match="different sample"):
        write_checkpoint(path, {"fingerprint": "two"})


def test_reconciliation_picks_the_least_advanced_part_of_a_joint_match() -> None:
    first = {"user": "U001", "claim": "Collects film scores", "outcome": "retained"}
    second = {
        "user": "U001",
        "claim": "collects the vinyl editions",
        "outcome": "citation_unresolved",
    }
    third = {"user": "U001", "claim": "Enjoys subtitled films", "outcome": "retained"}
    candidates, occurrences = merge_candidates(
        {
            "fingerprint": "stable",
            "baseline": [first, third],
            "grounded": [first, second],
        }
    )
    assert len(candidates) == 3
    assert all(set(item) == {"id", "user", "claim"} for item in candidates)
    keys = {item["claim"]: item["id"] for item in candidates}
    packet = {
        "windows": [
            {
                "w": 0,
                "fingerprint": "packet",
                "facts": [{"user": "U001", "claim": "Collects vinyl film scores"}],
                "candidates": candidates,
            }
        ]
    }
    private = {
        0: {
            "occurrences": occurrences,
            "responses": {
                "baseline": {"usable_responses": 1},
                "grounded": {"usable_responses": 1},
            },
        }
    }
    decisions = {
        "windows": [
            {
                "w": 0,
                "fingerprint": "packet",
                "complete": True,
                "verdicts": {item["id"]: "useful" for item in candidates},
                "links": {"0": "+".join((keys[first["claim"]], keys[second["claim"]]))},
            }
        ]
    }

    report = score_packet(packet, private, {"strata": ["natural"]}, decisions)

    assert report["strata"]["natural"]["baseline"]["reference_not_proposed"] == 1
    assert report["strata"]["natural"]["grounded"]["reference_citation_unresolved"] == 1
    assert report["strata"]["natural"]["grounded"]["pending_candidates"] == 1
    assert report["useful_unlinked"][0]["candidate"] == keys[third["claim"]]

    private[0]["responses"]["baseline"]["usable_responses"] = 0
    blocked = score_packet(packet, private, {"strata": ["natural"]}, decisions)
    assert not blocked["references"]
    assert blocked["strata"]["natural"]["grounded"]["excluded_from_pair"] == 1


def test_human_label_file_builds_blinded_reconciliation_and_a_report(tmp_path) -> None:
    from kryten_llm.components.memory.grounded_extractor import source_id
    from tests.eval.fact_diagnostic import reconciliation, review_windows, write_json

    sample = {
        "strata": ["natural"],
        "windows": [
            [
                {
                    "username": "U001",
                    "message": "I collect scores.",
                    "eligible": True,
                    "message_id": "m0",
                },
            ]
        ],
    }
    fingerprint = source_id(review_windows(sample)[0])
    write_json(tmp_path / "sample.json", sample)
    traces = tmp_path / "trace"
    traces.mkdir()
    row = {
        "user": "U001",
        "claim": "Collects film scores",
        "outcome": "retained",
        "proposed_source": "unknown",
        "resolved_source": "m0",
    }
    trace = {
        "fingerprint": fingerprint,
        "baseline": [row],
        "grounded": [row],
        "responses": {"baseline": {"usable_responses": 1}, "grounded": {"usable_responses": 1}},
    }
    write_json(traces / "00.json", trace)
    labels = tmp_path / "labels.json"
    write_json(
        labels,
        {
            "mode": "reference",
            "windows": [
                {
                    "w": 0,
                    "fingerprint": fingerprint,
                    "facts": [
                        {
                            "user": "U001",
                            "index": 0,
                            "quote": "collect scores",
                            "claim": "Collects scores",
                        }
                    ],
                }
            ],
        },
    )

    packet, private, source = reconciliation(tmp_path, labels)
    window = packet["windows"][0]
    assert window["candidates"] == [{"id": "C01", "user": "U001", "claim": "Collects film scores"}]
    assert window["source_lines"] == {"candidates": {"C01": [0]}, "references": [0]}
    assert window["fingerprint"] == source_id(
        {key: value for key, value in window.items() if key not in {"fingerprint", "source_lines"}}
    )
    assert "baseline" not in str(packet) and "retained" not in str(packet)
    result = score_packet(
        packet,
        private,
        source,
        {
            "windows": [
                {
                    "w": 0,
                    "fingerprint": window["fingerprint"],
                    "complete": True,
                    "verdicts": {"C01": "useful"},
                    "links": {"0": "C01"},
                }
            ]
        },
    )
    assert result["strata"]["natural"]["grounded"]["reference_retained"] == 1
    assert result["strata"]["natural"]["baseline"]["retained_useful"] == 1


@pytest.mark.parametrize(
    ("text", "is_dialogue"),
    [
        ('"I tell you, the moon is mine!"', True),
        ("“The moon is mine!” lol", True),
        ("lol 'Don't call the moon police!' #facepalm", True),
        ("‘I’m the captain!’ 😂", True),
        ("“Away with you” (laughs)", True),
        ("<b>&quot;I own the moon&quot;</b>", True),
        ('"Hurry," "The moon is escaping!"', True),
        (r'"He yelled \"run\" and bolted."', True),
        ('"Star Trek" is my favorite film.', False),
        ('I collect "Star Trek" soundtracks.', False),
        ('I watched "The Moon Gets Away" six times.', False),
        ('"There he goes," I watched this last Christmas.', False),
        ('"A quote without an ending', False),
        ("Don't call me after midnight.", False),
        ("lol", False),
        ("", False),
    ],
)
def test_quoted_dialogue_has_no_unquoted_statement(text: str, is_dialogue: bool) -> None:
    from kryten_llm.components.memory.chat_input import is_quoted_dialogue

    assert is_quoted_dialogue(text) is is_dialogue


def test_reconciliation_counts_a_reference_lost_at_the_quote_filter(tmp_path) -> None:
    from kryten_llm.components.memory.grounded_extractor import source_id
    from tests.eval.fact_diagnostic import reconciliation, review_windows, write_json

    sample = {
        "strata": ["natural"],
        "windows": [
            [
                {
                    "username": "U001",
                    "message": '"I collect scores."',
                    "eligible": True,
                    "message_id": "m0",
                },
            ]
        ],
    }
    fingerprint = source_id(review_windows(sample)[0])
    write_json(tmp_path / "sample.json", sample)
    original = tmp_path / "trace"
    original.mkdir()
    candidate = {"user": "U001", "claim": "Collects scores", "outcome": "retained"}
    write_json(
        original / "00.json",
        {
            "fingerprint": fingerprint,
            "baseline": [candidate],
            "grounded": [candidate],
            "responses": {"baseline": {"usable_responses": 1}, "grounded": {"usable_responses": 1}},
        },
    )
    variant = tmp_path / "quote-filter"
    variant.mkdir()
    write_json(
        variant / "00.json",
        {
            "fingerprint": fingerprint,
            "grounded_no_quotes": [],
            "filtered_sources": ["m0"],
            "responses": {"grounded_no_quotes": {"usable_responses": 0, "skipped_no_focus": True}},
        },
    )
    labels = tmp_path / "labels.json"
    write_json(
        labels,
        {
            "mode": "reference",
            "windows": [
                {
                    "w": 0,
                    "fingerprint": fingerprint,
                    "facts": [
                        {
                            "user": "U001",
                            "index": 0,
                            "quote": "collect scores",
                            "claim": " Collects scores ",
                        },
                    ],
                }
            ],
        },
    )
    packet, private, source = reconciliation(tmp_path, labels, quote_filter=True)
    decisions = {
        "windows": [
            {
                "w": 0,
                "fingerprint": packet["windows"][0]["fingerprint"],
                "complete": True,
                "verdicts": {"C01": "useful"},
                "links": {"0": "C01"},
            }
        ]
    }

    report = score_packet(packet, private, source, decisions)

    assert report["strata"]["natural"]["grounded"]["reference_retained"] == 1
    assert report["strata"]["natural"]["grounded_no_quotes"]["reference_quote_filtered"] == 1
    assert report["strata"]["natural"]["grounded_no_quotes"]["windows"] == 1


def test_blank_reference_links_are_unlinked_and_preserve_verdict_counts() -> None:
    window = {
        "w": 0,
        "fingerprint": "packet",
        "facts": [{"user": "U001", "claim": "Collects scores"}],
        "candidates": [{"id": "C01", "user": "U001", "claim": "Collects film scores"}],
    }
    trace = {
        0: {
            "occurrences": {"C01": [("baseline", {"outcome": "retained"})]},
            "responses": {"baseline": {"usable_responses": 1}, "grounded": {"usable_responses": 1}},
        }
    }
    result = score_packet(
        {"windows": [window]},
        trace,
        {"strata": ["natural"]},
        {
            "windows": [
                {
                    "w": 0,
                    "fingerprint": "packet",
                    "complete": True,
                    "verdicts": {"C01": "useful"},
                    "links": {},
                }
            ]
        },
    )
    arms = result["strata"]["natural"]
    assert arms["baseline"]["retained_useful"] == 1
    assert arms["baseline"]["reference_unlinked"] == arms["grounded"]["reference_unlinked"] == 1
    assert (
        arms["baseline"]["reference_not_proposed"]
        == arms["grounded"]["reference_not_proposed"]
        == 0
    )


@pytest.mark.parametrize(
    ("proposals", "usable", "expected"),
    [
        ([{"claim": "a grounded proposal"}], 1, "grounded_proposed"),
        ([], 0, "grounded_response_failed"),
    ],
)
async def test_recovery_skips_nonempty_or_failed_discovery(
    monkeypatch, proposals, usable, expected
) -> None:
    import logging

    from kryten_llm.models.config import ExtractorConfig
    from tests.eval import recovery_audit

    async def grounded(*_):
        return proposals, {"usable_responses": usable}, {}

    def reject_model(*_, **__):
        raise AssertionError("Recovery should not start")

    monkeypatch.setattr(recovery_audit, "run_grounded", grounded)
    monkeypatch.setattr(recovery_audit, "TraceModel", reject_model)
    result = await recovery_audit.replay(
        [
            {
                "message_id": "m",
                "eligible": True,
                "username": "U001",
                "message": "I collect film scores.",
            }
        ],
        None,
        ExtractorConfig(type="llm"),
        logging.getLogger(),
    )
    assert result == {"status": expected, "candidates": []}


def test_recovery_review_stays_blind_and_scores_both_outcomes() -> None:
    from tests.eval.recovery_audit import review_packet, score

    sample = {
        "windows": [
            [
                {
                    "username": "U001",
                    "message": "I collect scores.",
                    "eligible": True,
                    "message_id": "m0",
                },
            ]
        ]
    }
    candidates = [
        {"user": "U001", "claim": f"Claim {i}", "source_index": 0, "admitted": i < 20}
        for i in range(40)
    ]
    packet, manifest = review_packet(
        sample, [{"status": "recovery_checked", "candidates": candidates}]
    )
    win = packet["windows"][0]
    assert len(win["candidates"]) == 20
    assert all(set(candidate) == {"id", "user", "claim"} for candidate in win["candidates"])
    assert manifest["review_sample"] == {"admitted": 14, "withheld": 6}
    result = score(
        manifest,
        {
            "mode": "reconciliation",
            "windows": [
                {
                    "w": 0,
                    "complete": True,
                    "fingerprint": win["fingerprint"],
                    "verdicts": {candidate["id"]: "useful" for candidate in win["candidates"]},
                }
            ],
        },
    )
    assert result["reviewed"] == {"admitted": {"useful": 14}, "withheld": {"useful": 6}}


async def test_recovery_requires_a_same_speaker_citation_and_exact_review_quote(
    monkeypatch,
) -> None:
    import logging
    from types import SimpleNamespace

    from kryten_llm.models.config import ExtractorConfig
    from tests.eval import recovery_audit

    async def grounded(*_):
        return [], {"usable_responses": 1}, {}

    class Baseline:
        def __init__(self, model, *_args, **_kwargs):
            model.valid = 1

        async def extract(self, *_args):
            return [
                SimpleNamespace(
                    target_user="U001",
                    summary=summary,
                    category="hobby",
                    confidence=0.9,
                    sentiment=0.5,
                    evidence={"index": index},
                )
                for index, summary in [
                    (0, "Collects scores"),
                    (0, "Composes operas"),
                    (1, "Has home studio"),
                ]
            ]

    class Verifier:
        def __init__(self, _, _cfg, *, verifier, logger):
            self.verifier = verifier

        async def _review(self, _, draft):
            assert set(draft) == {0, 1}
            self.verifier.valid = 1
            return {
                0: {"status": "supported", "message_id": "m0", "quote": "collect scores"},
                1: {"status": "supported", "message_id": "m0", "quote": "compose operas"},
            }

        _proof = staticmethod(recovery_audit.GroundedFactExtractor._proof)
        _citation_issue = staticmethod(recovery_audit.GroundedFactExtractor._citation_issue)

    monkeypatch.setattr(recovery_audit, "run_grounded", grounded)
    monkeypatch.setattr(recovery_audit, "LLMFactExtractor", Baseline)
    monkeypatch.setattr(recovery_audit, "GroundedFactExtractor", Verifier)
    result = await recovery_audit.replay(
        [
            {
                "message_id": "m0",
                "eligible": True,
                "username": "U001",
                "message": "I collect scores.",
            },
            {
                "message_id": "m1",
                "eligible": True,
                "username": "U002",
                "message": "I have a home studio.",
            },
        ],
        None,
        ExtractorConfig(type="llm"),
        logging.getLogger(),
    )

    assert result["status"] == "recovery_checked"
    assert [(c["claim"], c["admitted"]) for c in result["candidates"]] == [
        ("Collects scores", True),
        ("Composes operas", False),
    ]
