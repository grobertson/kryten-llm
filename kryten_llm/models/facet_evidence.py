"""Versioned wire data for the proposed personality service integration."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    StringConstraints,
    model_validator,
)

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=256)]
DecimalSequence = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]*)$")]
ObservationKind = Literal["chat"]
Admission = Literal[
    "admitted",
    "guest_ephemeral",
    "identity_uncertain",
    "unverified_replay",
    "ignored_bot",
    "shadow_muted",
    "wrong_scope",
    "control_command",
]


def observation_id(bot_id: str, room_id: str, source_message_id: str, kind: ObservationKind) -> str:
    """Return the same publish/retry key for the same scoped source event."""
    identity = json.dumps(
        [bot_id, room_id, source_message_id, kind], ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class ObservationEvidence(WireModel):
    kind: ObservationKind
    source_message_id: Identifier
    source_quality: Literal["live_envelope", "verified_replay", "unverified_replay"]
    source_time: AwareDatetime
    ingress_order: DecimalSequence
    trace_id: Identifier
    bot_id: Identifier
    room_id: Identifier
    observation_id: Identifier
    user_id: Identifier | None = None
    admission_epoch: NonNegativeInt | None = None
    admission: Admission

    @model_validator(mode="after")
    def check_admission(self) -> ObservationEvidence:
        if self.observation_id != observation_id(
            self.bot_id, self.room_id, self.source_message_id, self.kind
        ):
            raise ValueError("Observation key does not match the scoped source identity")
        if self.admission == "admitted":
            if self.user_id is None or self.admission_epoch is None:
                raise ValueError("Durable admission requires a user ID and an erasure epoch")
            if self.source_quality == "unverified_replay":
                raise ValueError("Unverified replay cannot be durably admitted")
        return self

    def validate_route(self, bot_id: str, room_id: str) -> None:
        """Compare the payload to the verified subject and room binding."""
        if self.bot_id != bot_id or self.room_id != room_id:
            raise ValueError("Observation does not match the bot and room binding")


class ObservationEvidenceV1(ObservationEvidence):
    schema_version: Literal[1]


class SubjectEpoch(WireModel):
    user_id: Identifier
    epoch: NonNegativeInt


class ObservationEvidenceV2(ObservationEvidence):
    schema_version: Literal[2]
    related_subjects: Annotated[tuple[SubjectEpoch, ...], Field(min_length=1, max_length=16)]

    @model_validator(mode="after")
    def validate_subjects(self) -> ObservationEvidenceV2:
        keys = {item.user_id for item in self.related_subjects}
        if len(keys) != len(self.related_subjects) or self.user_id in keys:
            raise ValueError("Related subjects must be distinct and exclude the speaker")
        return self


class GenerationContextV1(WireModel):
    profile_revision: Identifier
    room_sequence: DecimalSequence
    relationship_revision: Identifier | None
    memory_policy_revision: Identifier


class ReplyPartV1(WireModel):
    part_index: NonNegativeInt
    status: Literal["dispatched", "failed", "unknown", "dry_run", "confirmed"]
    dispatch_request_id: Identifier | None = None
    channel_receipt_id: Identifier | None = None

    @model_validator(mode="after")
    def check_delivery_evidence(self) -> ReplyPartV1:
        if self.status == "dispatched" and not self.dispatch_request_id:
            raise ValueError("Dispatched parts require a transport request ID")
        if self.status == "confirmed" and not self.channel_receipt_id:
            raise ValueError("Confirmation requires an independently correlated channel receipt")
        if self.status != "confirmed" and self.channel_receipt_id is not None:
            raise ValueError("Channel receipt requires confirmed status")
        if self.status == "dry_run" and self.dispatch_request_id is not None:
            raise ValueError("Dry runs have no dispatch request")
        return self


class RelatedTransitionV1(WireModel):
    sequence: DecimalSequence
    profile_revision: Identifier


class ReplyEvidenceV1(WireModel):
    schema_version: Literal[1]
    bot_id: Identifier
    room_id: Identifier
    source_message_id: Identifier
    reply_attempt_id: Identifier
    trace_id: Identifier
    generation: GenerationContextV1
    parts: tuple[ReplyPartV1, ...]
    related_transition: RelatedTransitionV1 | None = None

    @model_validator(mode="after")
    def check_part_order(self) -> ReplyEvidenceV1:
        if [part.part_index for part in self.parts] != list(range(len(self.parts))):
            raise ValueError("Part indexes must be unique, consecutive, and zero-based")
        return self
