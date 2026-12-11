# Reconstructed mention conversations

The approved plan is in [PLAN.md](PLAN.md). Kryten reconstructs explicit message
history and uses each provider's configured endpoint. There is no LM Studio-specific
routing or server-side continuation integration. The config accepts only `off` and
`reconstructed`.

## Configuration

```json
{
  "conversation": {
    "mode": "reconstructed",
    "max_turns": 8,
    "idle_seconds": 600,
    "lifetime_seconds": 3600,
    "capacity": 128,
    "room_context_messages": 8
  }
}
```

This is opt-in and requires the existing verified `live_facets` personality/room
binding. Only admitted explicit mentions participate. Autonomous replies, media
triggers, commands, Observers and dry runs retain their current request flow.
Session requests and fallback receive the same reconstructed roles, using each
provider's own configured API mode and sampling settings. The pilot uses its
existing Chat Completions endpoint. Existing generic Responses support remains
available to providers configured for that API, with `store:false`.

Each person/bot/room has a separate expiring ledger. Eight admitted requests is a
hard bound, including rejected/failed attempts so they cannot grow a session
indefinitely. Ten minutes idle or one hour absolute also ends a session. Context
and configuration/profile changes can rebuild earlier. The existing non-system
context character budget includes the fresh snapshot and all retained dialogue;
history is reset rather than silently exceeding it. A small current request that
cannot fit the snapshot budget uses the original stateless request flow.

Sessions survive a short service restart. Overlapping requests are fenced by an
atomic per-person lease; a busy or duplicate source does not generate a second
reply. Stalled leases expire after at most 300 seconds, and expired workers fail
their pre-dispatch checks. Reads refuse expired rows immediately; a sixty-second
maintenance task physically removes expired rows and prunes session inspection.

## What is retained

Only admitted user turns, source identities, bounded pending formatted parts and
uniquely observed own-account public echoes enter the session ledger. Current
approved notes, media, mood, relationship guidance and surrounding room snapshots
are reconstructed on every request and are not stored as historical dialogue.
Other speakers remain attributed data. Their quoted text is never an assistant
message. Reasoning and unformatted model output never become assistant history.

`send_chat` currently supplies dispatch IDs, not delivery receipts. The controller
therefore matches a fresh, non-shadow live echo from the bound bot account and
room against exactly one armed formatted part. It decodes the CyTube HTML envelope
once and allows two seconds of timestamp precision tolerance. Ambiguous identical
answers remain unconfirmed. Merely preparing or dispatching a part is insufficient.
Partial replies retain only observed parts. Nothing automatically republishes an
uncertain answer. These conservative omissions can reduce continuity when echoes
are missing; they avoid inventing something the user supposedly heard.

Erasing any participant conservatively deletes all sessions in that room because
assistant dialogue can derive from public context. Epoch/profile/generation fences
are rechecked before dispatch. Pending coordinator erasures also block replies.
Legacy self-service and operator fact-forget paths invalidate room dialogue.
Inspection removes expired/erased session evidence on reads and in maintenance.
The existing operational response-log policy is unchanged; reconstructed transcript
payloads are not additionally dumped into debug logs.

The personality owner migrates the additive schema. Give the existing LLM journal
writer only `SELECT, INSERT, UPDATE, DELETE` on
`public.personality_conversation_session`, alongside its existing journal reads and
bot-row locking privilege. It must not own tables or run schema migrations.

## Inspection

Prompt metadata includes `conversation` (mode, session ID, age, reset reason,
retained message count, Kryten history source, echo basis) and `request_messages`
(exact ordered roles).
Completion metadata includes input/output/total tokens and provider elapsed time.
The Console's Final request and Ordered messages views display actual reconstructed
roles; older two-role records still display correctly. Session evidence is bounded
by the session rather than retained for the entire process lifetime.

## Historical endpoint experiment

The earlier LM Studio experiment reconstructed supplied assistant history correctly.
Two synthetic stored-response probes did not obey changing top-level instructions.
`GET` and `DELETE /v1/responses/{id}` returned HTTP 200 bodies containing
`Unexpected endpoint or method`; HTTP status alone is not a capability check.
Only synthetic markers were used, with no personal data or public messages.
The user subsequently chose to remove endpoint-specific routing and retain
provider-independent history. The results below describe the retired routing
experiment, not a benchmark of the current portable implementation.

Twelve alternating matched follow-ups per mode used the pilot's persona/model and
sampling controls after warming both paths. Both answered all twelve invented-code
questions correctly, with no errors. Baseline median/max were 0.707/1.217 seconds;
reconstructed Responses median/max were 0.676/1.060 seconds. The observed upper-tail
ratio was 0.871. With twelve samples the reported p95 is effectively the maximum:
this is a small pilot gate, not a production p95 estimate, proof of improved
continuity, or a guarantee about long conversations and contention.

Regression checks cover explicit roles and Chat Completions fallback, live handler
scope, rejection/partial/erased delivery, restart, replay, concurrency, expiry,
context/config bounds, ambiguous echoes and restricted writer privileges. Rollout
evidence and rollback details belong in DEPLOYMENT.md.
