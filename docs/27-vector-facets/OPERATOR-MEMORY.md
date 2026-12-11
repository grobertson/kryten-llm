# Bot memory and relationship operator

The Console has three bot- and room-scoped views. People shows recorded
relationship measurements linked to their Observer turns. Memory shows
active facts and episodes, with the 20 most recent revisions and any
permitted source quotations. Erasure receipts show acknowledgments from
the configured deployment sinks.

## Data ownership

The Kryten-LLM `BotMemory` store accepts records from a trusted writer.
Each admission carries a stable record ID, exact source quotes, and the
captured erasure epochs for all associated people. Quote matching checks
that a supporting span exists. Truth and attribution still belong to the
admission workflow.

Fact and episode lifecycles are scoped to a bot and room. A correction
appends a new operator revision and preserves admission evidence. A
retention change applies to new records of that kind. Scheduled expiration
and manual expiry remove retained text, source quotes, and correction
history. Minimal record markers prevent replay from recreating deleted
records.

The existing extractor and shared legacy vector store remain on their
current path. The new store can be populated by synthetic fixtures or a
trusted v2 writer through `BotMemory.admit`. Connect and validate the
live writer and recall adapter during the Phase D cutover. Preserve the
separate legacy store and broker erasure gates before a live migration.

## Run the service endpoints

Run `kryten-memory-operator` once per enabled bot with these settings.

| Environment setting | Purpose |
| --- | --- |
| `KRYTEN_MEMORY_DB_DSN` | PostgreSQL database for the bot-owned store |
| `KRYTEN_MEMORY_BOT`, `KRYTEN_MEMORY_ROOMS` | Stable bot ID and a JSON array of permitted room IDs |
| `KRYTEN_MEMORY_NATS_URL`, `KRYTEN_MEMORY_DOMAIN`, `KRYTEN_MEMORY_CHANNEL` | NATS and SDK connection settings |
| `KRYTEN_MEMORY_COMMAND_SUBJECT`, `KRYTEN_MEMORY_COMMAND_SECRET` | Private responder subject and gateway signing secret |
| `KRYTEN_MEMORY_ERASE_SECRET` | Separate signing secret for the coordinator |
| `KRYTEN_MEMORY_ERASURE_LEDGER_DSN`, `KRYTEN_MEMORY_ERASURE_SINK` | Independent ledger and registered sink ID. Configure both for a coordinated deployment. |

The memory responder holds operator access while erasure is pending at its
sink. The personality responder holds personal evidence reads while its
own sink is pending. Completed sinks can resume reads after their local
write fence and scrub have committed. Keep restored sinks unavailable until
the independent ledger has been replayed through `reconcile_restored_sink`.

In the personality responder, enable the coordinator with
`KRYTEN_PERSONALITY_FORGET_LEDGER_DSN`. Set
`KRYTEN_PERSONALITY_FORGET_REQUIRED` to a JSON array of every serving sink,
including `personality`, and configure remote memory responders in
`KRYTEN_PERSONALITY_FORGET_MEMORY_SINKS` as a JSON object keyed by sink ID.
Each mapping has `subject`, `bot`, and `secret_env`. An unavailable
required sink keeps the receipt pending. Register legacy and retained broker
sinks as required before a live rollout. Store the ledger outside the
databases that can be restored independently.

The gateway maps bot IDs to responders in `personality_memory_subjects`
and uses the secret selected by `personality_memory_secret_env`. Bot and
room IDs must match the personality and memory registrations. Use separate
operator scopes and private NATS ACLs for the gateway and coordinator.
[API reference](../../../kryten-api-gate/API_REFERENCE.md#personality)

## Verify with disposable services

Run from `kryten-personality` with the sibling Kryten-LLM repo and
`kryten-api-gate/src` on `PYTHONPATH`. Set
`KRYTEN_PROFILE_TEST_IMAGE=docker.io/library/postgres:18-alpine` and, for
Podman loopback host networking, `KRYTEN_PROFILE_TEST_NETWORK=host`.

```sh
uv run --locked --with 'fastapi>=0.115,<0.116' --with httpx --with emoji --with jinja2 --with pgvector pytest -q
```

The end-to-end fixture uses isolated PostgreSQL and a disposable NATS
broker. It checks read and edit permissions, cross-bot and cross-room
isolation, original quotes, stale corrections, retention, and pending
erasure when a required sink is offline.
