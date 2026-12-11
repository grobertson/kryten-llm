from collections import Counter

from tests.eval.extraction_audit import (
    Claim,
    adjudicate,
    grade_parser,
    outcomes,
    reference_parser,
    sample_log,
    statistics,
    verifier_parser,
)

WINDOW = [
    {"username": "U001", "message": "I collect soundtrack records, especially jazz."},
    {"username": "U002", "message": "I'll put the kettle on."},
]


def test_sample_is_repeatable_and_returns_pseudonyms(tmp_path):
    log = tmp_path / "synthetic.log"
    log.write_text(
        "".join(
            f"12:00:01 <Alice>: Alice mentioned Bob at https://example.test/{i}\n"
            f"12:00:02 <Bob>: Thanks, Alice. The reference number is {i}.\n"
            "12:00:03 <[server]>: a server event\n"
            for i in range(20)
        ),
        encoding="utf-8",
    )

    result = sample_log(str(log), 4, 2, 293, False)

    assert result == sample_log(str(log), 4, 2, 293, False)
    assert result["population"] == 40
    assert result["speakers"] == 2
    assert len(result["windows"]) == 4
    for window in result["windows"]:
        assert len(window) == 2
        assert all(msg["username"] in {"U001", "U002"} for msg in window)
        assert all(
            "Alice" not in msg["message"] and "https://" not in msg["message"] for msg in window
        )


def test_grounding_rejects_wrong_speaker_and_invented_quote():
    stats = Counter()
    references = reference_parser([WINDOW], stats)
    assert references(
        0,
        {
            "facts": [
                {
                    "user": "U001",
                    "index": 0,
                    "quote": "collect soundtrack records",
                    "claim": "Collects records",
                },
                {
                    "user": "U002",
                    "index": 0,
                    "quote": "collect soundtrack records",
                    "claim": "Collects records",
                },
                {
                    "user": "U001",
                    "index": 0,
                    "quote": "collect vinyl records",
                    "claim": "Collects vinyl",
                },
            ],
        },
    ) == [["U001", "Collects records"]]
    assert stats["rejected_grounding"] == 2

    claims = [
        [
            Claim("U001", "Collects records", 0, 0.85),
            Claim("U001", "Collects vinyl", 0, 0.85),
            Claim("U002", "Collects records", 0, 0.85),
        ]
    ]
    verify = verifier_parser([WINDOW], claims, [{0, 1}], stats)
    assert verify(
        0,
        {
            "accepted": [
                {"id": 0, "quote": "collect soundtrack records"},
                {"id": 1, "quote": "collect vinyl records"},
                {"id": 2, "quote": "collect soundtrack records"},
            ]
        },
    ) == {0}
    assert stats["rejected_verification"] == 2


def test_coverage_counts_split_facts_within_each_policy():
    refs = {0: [["U001", "Collects soundtrack records and especially likes jazz."]]}
    claimed = [{0, 1, 2}]
    grade = grade_parser(claimed, refs)
    grades = {
        0: grade(
            0,
            {
                "grades": [
                    {"id": 0, "label": "ok", "covers": []},
                    {"id": 1, "label": "ok", "covers": []},
                    {"id": 2, "label": "transient", "covers": []},
                ],
                "joint": [{"ref": 0, "ids": [0, 1]}],
            },
        ),
    }
    selected = {"confidence": claimed, "source": [{0, 1}], "verified": [{0}]}

    pairs, labels = outcomes(refs, grades, selected)
    report = statistics(pairs, 299)

    assert labels["confidence"] == {"ok": 2, "transient": 1}
    assert report["confidence"]["precision_pct"] == 66.7
    assert report["source"]["coverage_pct"] == 100.0
    assert report["source"]["precision_delta_interval"] == [33.3, 33.3]
    assert report["verified"]["coverage_delta_interval"] == [-100.0, -100.0]


async def test_batch_response_with_missing_window_retries_each_window():
    class FakeModels:
        def __init__(self):
            self.errors = Counter()
            self.requests = []

        async def json_response(self, model, prompt, payload, limit, schema):
            self.requests.append([entry["w"] for entry in payload])
            return {"windows": [{"w": payload[0]["w"], "facts": []}]}

    models = FakeModels()
    responses = await adjudicate(
        models,
        "reference",
        "mock",
        "mock",
        {0: {"w": 0}, 1: {"w": 1}},
        lambda _, obj: obj["facts"],
        batch_size=2,
        limit=100,
    )

    assert responses == {0: [], 1: []}
    assert models.requests == [[0, 1], [0], [1]]
    assert models.errors == {"reference:ValueError": 1}


def test_context_sampling_preserves_focus_and_masks_extra_rows(tmp_path):
    log = tmp_path / "example.log"
    log.write_text(
        "".join(f"12:00:01 <Ada>: Source number {i}.\n" for i in range(60)),
        encoding="utf-8",
    )

    result = sample_log(str(log), 3, 4, 293, False, context=3)

    for window in result["windows"]:
        assert [r["eligible"] for r in window] == [False] * 3 + [True] * 4 + [False] * 3
        assert len({row["message_id"] for row in window}) == 10


def test_human_packet_is_blinded_and_checks_exact_focus_quote():
    import copy

    import pytest

    from tests.eval.grounded_audit import human_reference, label_packet

    windows = [
        [
            {"username": "Ada", "message": "I play guitar.", "eligible": False},
            {"username": "Ada", "message": "I collect jazz records.", "eligible": True},
        ]
    ]
    shared = {
        0: {
            "w": 0,
            "rows": [[0, "Ada", "I play guitar."], [1, "Ada", "I collect jazz records."]],
            "eligible": [1],
            "playing_title": "An Invented Title",
        },
    }
    packet = label_packet(shared)
    window = packet["windows"][0]
    assert window["facts"] is None and "candidates" not in window
    window["facts"] = [
        {
            "user": "Ada",
            "index": 1,
            "quote": "collect jazz records",
            "claim": "Collects jazz records",
        }
    ]
    assert human_reference(packet, shared, windows) == {0: [["Ada", "Collects jazz records"]]}

    bad = copy.deepcopy(packet)
    bad["windows"][0]["facts"] = [
        {"user": "Ada", "index": 0, "quote": "play guitar", "claim": "Plays guitar"}
    ]
    with pytest.raises(ValueError, match="eligible source"):
        human_reference(bad, shared, windows)
    window["fingerprint"] = "different"
    with pytest.raises(ValueError, match="different sample"):
        human_reference(packet, shared, windows)


def test_pinned_grader_requires_every_candidate_and_checks_coverage_subjects():
    import pytest

    from tests.eval.extraction_audit import Claim
    from tests.eval.grounded_audit import grade_format, parse_grade

    ids = {0, 1, 2}
    claims = [
        Claim("Ada", "Collects jazz records", 0, 0.9),
        Claim("Ada", "Prefers recordings on vinyl", 1, 0.9),
        Claim("Bo", "Collects vinyl jazz records", 2, 0.9),
    ]
    references = [["Ada", "Collects vinyl jazz records"]]
    contract = grade_format(ids, len(references))["json_schema"]["schema"]
    assert contract["properties"]["retention"]["required"] == ["c0", "c1", "c2"]

    result = {
        "retention": {"c0": "ok", "c1": "ok", "c2": "ok"},
        "coverage": {"r0": [["c2"], ["c0", "c1"]]},
    }
    grades, joint = parse_grade(result, ids, references, claims)
    assert not grades[2][1]
    assert joint == [(0, {0, 1})]

    del result["retention"]["c0"]
    with pytest.raises(ValueError, match="omitted a candidate"):
        parse_grade(result, ids, references, claims)


async def test_grounded_audit_runs_all_arms_and_the_shared_grader(monkeypatch, capsys):
    import json
    from types import SimpleNamespace

    from tests.eval import grounded_audit
    from tests.eval.extraction_audit import Claim

    async def sample(_):
        return {
            "windows": [
                [
                    {
                        "username": "Ada",
                        "message": "I collect records.",
                        "message_id": "fixed",
                        "eligible": True,
                    }
                ]
            ],
            "population": 1,
            "speakers": 1,
        }

    async def baseline(*_):
        return [[Claim("Ada", "Collects records", 0, 0.9)]]

    async def grounded(*_):
        return await baseline()

    async def judge(self, model, prompt, payload, limit, schema):
        item = payload[0]
        if "candidates" not in item:
            return {
                "windows": [
                    {
                        "w": 0,
                        "facts": [
                            {
                                "user": "Ada",
                                "index": 0,
                                "quote": "collect records",
                                "claim": "Collects records",
                            }
                        ],
                    }
                ]
            }
        assert schema["json_schema"]["schema"]["properties"]["retention"]["required"] == ["c0"]
        return {"retention": {"c0": "ok"}, "coverage": {"r0": [["c0"]]}}

    monkeypatch.setattr(grounded_audit, "fetch_sample", sample)
    monkeypatch.setattr(grounded_audit, "extract", baseline)
    monkeypatch.setattr(grounded_audit, "grounded", grounded)
    monkeypatch.setattr(grounded_audit.LocalModels, "json_response", judge)
    await grounded_audit.run(
        SimpleNamespace(
            playing_titles=None,
            label_packet=None,
            human_labels=None,
            context=1,
            seed=25,
            concurrency=1,
            batch_size=1,
        )
    )

    output = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    scores = next(item for item in output if item["stage"] == "results")
    assert scores["graded"] == 1 and scores["omitted"] == []
    for arm in grounded_audit.ARMS:
        assert scores["metrics"][arm]["covered"] == 1
