# A5 — Durable state journal

Implementation lives in the sibling `kryten-personality` repository, version
0.2.0. The worker validates the frozen A1 observation schema and checks bot
and room against its configured subject route. Durable intake stores a
receipt and a pending job in one transaction. The input ack follows commit.
Rejected deliveries retain only stream coordinates and a reason code.

The scoring lease pins the active revision and room sequence. Scoring runs
outside the transaction. On completion the journal locks the bot row also
used for profile activation and epoch changes. It checks lease ownership,
expiry, revision, prior state, the erasure epoch, and the applied input
watermark. A successful commit writes the transition, room state,
checkpoint when due, job disposition, and outbox row together. Playback
uses recorded vectors.

Notifications carry a stable ID and committed sequence. An uncertain
publish result leaves a retryable outbox lease. A duplicate stream receipt
can complete that lease. Consumers can deduplicate by event ID and catch
up from the journal even if a notification is missing.

The isolated PostgreSQL and loopback JetStream test checks lost producer
and outbox receipts, failure after intake commit and before ack, restart
and redelivery, and exactly one applied state transition. Further cases
check stale revisions, an erasure fence, lease replacement, expiry,
history replay, rejected deliveries, and bot isolation.

B1 can build read-only gateway commands over committed state and history.
C1 supplies the live observation and scoring adapter. C3 owns
deployment-wide erasure and retention.
[Worker usage](../../../kryten-personality/README.md#wire-a-journal-worker)
