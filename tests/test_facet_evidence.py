"""Validate the v1 contract against synthetic ingress and reply traces."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from kryten_llm.models.facet_evidence import ObservationEvidenceV1, ReplyEvidenceV1, ReplyPartV1

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures" / "facet_evidence.v1.json").read_text(encoding="utf-8")
)


def observation(case: str) -> ObservationEvidenceV1:
    return ObservationEvidenceV1.model_validate_json(json.dumps(FIXTURES["observations"][case]))


def reply(case: str) -> ReplyEvidenceV1:
    return ReplyEvidenceV1.model_validate_json(json.dumps(FIXTURES[case]))


def test_scoped_source_ids_survive_retry_and_preserve_repeats() -> None:
    primary = observation("primary")
    secondary = observation("secondary")
    retry = observation("retry")
    repeat = observation("same_text_distinct_source")
    assert primary.source_message_id == secondary.source_message_id == retry.source_message_id
    assert primary.observation_id == retry.observation_id
    assert primary.observation_id != secondary.observation_id
    assert primary.observation_id != repeat.observation_id
    text = FIXTURES["synthetic_text"]
    assert text["primary"] == text["same_text_distinct_source"]
    primary.validate_route("primary", "fixture-room")
    with pytest.raises(ValueError, match="binding"):
        primary.validate_route("secondary", "fixture-room")
    with pytest.raises(ValueError, match="binding"):
        primary.validate_route("primary", "another-room")


@pytest.mark.parametrize(
    ("case", "status"),
    [
        ("replay", "unverified_replay"),
        ("guest", "guest_ephemeral"),
        ("unknown", "identity_uncertain"),
        ("ignored", "ignored_bot"),
        ("muted", "shadow_muted"),
        ("wrong_scope", "wrong_scope"),
        ("control", "control_command"),
    ],
)
def test_ineligible_observations_have_explicit_dispositions(case: str, status: str) -> None:
    assert observation(case).admission == status


def test_unverified_replay_and_invalid_keys_cannot_be_admitted() -> None:
    primary = FIXTURES["observations"]["primary"]
    with pytest.raises(ValidationError, match="Unverified replay"):
        ObservationEvidenceV1.model_validate_json(
            json.dumps({**primary, "source_quality": "unverified_replay"})
        )
    with pytest.raises(ValidationError, match="erasure epoch"):
        ObservationEvidenceV1.model_validate_json(json.dumps({**primary, "admission_epoch": None}))
    with pytest.raises(ValidationError, match="scoped source identity"):
        ObservationEvidenceV1.model_validate_json(json.dumps({**primary, "bot_id": "secondary"}))


def test_reply_pin_is_independent_of_delivery_and_later_transition() -> None:
    evidence = reply("multipart")
    assert [part.status for part in evidence.parts] == ["dispatched", "failed", "unknown"]
    assert evidence.generation.room_sequence == "9007199254740993"
    assert evidence.generation.profile_revision == "profile-7"
    assert evidence.related_transition is not None
    assert evidence.related_transition.profile_revision == "profile-8"
    assert reply("dry_run").parts[0].status == "dry_run"
    with pytest.raises(ValidationError, match="independently correlated"):
        ReplyPartV1(part_index=0, status="confirmed", dispatch_request_id="dispatch-only")
    with pytest.raises(ValidationError, match="unique, consecutive"):
        ReplyEvidenceV1.model_validate_json(
            json.dumps({**FIXTURES["multipart"], "parts": [{"part_index": 1, "status": "failed"}]})
        )
