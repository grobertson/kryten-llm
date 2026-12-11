# Ingress and reply evidence contract v1

The executable DTOs are in `kryten_llm/models/facet_evidence.py`. The synthetic
examples are in `tests/fixtures/facet_evidence.v1.json`. This sortie supplies
wire shapes and validation. The transport, observation adapter, and Observer
worker are implemented in later sorties. Existing chat and memory handlers
continue on their current paths.

## What the current source can prove

| Boundary | Source trace and disposition |
| --- | --- |
| Robot ingress | [RawEvent](../../../Kryten-Robot/kryten/raw_event.py#L45) assigns a UUID to an envelope. [Event publisher](../../../Kryten-Robot/kryten/event_publisher.py#L233) constructs it per frame and [retries that same envelope](../../../Kryten-Robot/kryten/event_publisher.py#L348). It is usable as the source ID for those same-envelope retries. A regenerated frame can receive a new ID. Until upstream supplies stable reconnect/history provenance, such replay is ineligible for durable updates. |
| SDK decode | [ChatMessageEvent](../../../kryten-py/src/kryten/models.py#L59) and [its decoder](../../../kryten-py/src/kryten/client.py#L2579) carry the envelope correlation, room, username, and rank. A stable registered account ID is absent from this DTO. Establish a tested room-scoped binding or retain an ephemeral disposition. A rank field alone is insufficient proof of a durable identity. |
| LLM admission | [The listener](../../kryten_llm/components/listener.py#L36) filters system and ignored bot users and shadow-muted messages. [Chat intake](../../kryten_llm/service.py#L530) creates another trace ID, checks event deduplication, and then [deduplicates recent content](../../kryten_llm/components/context_manager.py#L328). That second deduplication can collapse deliberate repeats. It also schedules current memory observation before [self-service classification](../../kryten_llm/service.py#L617). C1 must classify scope, eligibility, and self-service commands before adding observations. The new path needs source-level deduplication independent of the existing reply context check. |
| Reply dispatch | [SDK send_chat](../../../kryten-py/src/kryten/client.py#L692) returns a NATS request ID. [The multipart loop](../../kryten_llm/service.py#L975) may dispatch only some parts. The [Robot say handler](../../../Kryten-Robot/kryten/robot_command_handler.py#L345) can return success without proof of public display. Record dispatch, failure, or uncertainty per part. Confirm only with a trustworthy correlated channel receipt. Unknown delivery stays out of behavioral evidence. |

## Handoff

Use the observed source envelope ID for eligible live input, preserving it
through retries. The publication key is SHA-256 of the compact UTF-8 JSON
array `[bot_id, room_id, source_message_id, kind]`. A3 reuses this key for
broker retries. The receiver validates the broker subject and authorized bot
and room binding before accepting the payload. The DTO verifies the key and
shape. Admission, identity resolution, and receipt verification are producer
and service responsibilities.

The examples exercise two bots reading one envelope and a single bot receiving
distinct messages with equal text. The same receipt key is reused on envelope
retry. Registered observations carry a user and the captured erasure epoch.
Ingress order and state sequence are decimal strings so JavaScript preserves
large values exactly. A reply part is keyed by its attempt ID and zero-based
index. The generation revision is captured once before dispatch. Any later
Observer transition is recorded separately and can have another revision.

Run the checks from the Kryten-LLM root.

```sh
uv run --no-sync pytest tests/test_facet_evidence.py
```
