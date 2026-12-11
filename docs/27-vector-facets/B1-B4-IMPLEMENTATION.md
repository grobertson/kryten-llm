# Connected personality operator

The Kryten workspace in ManicPixie connects to the private API Gateway
using a bot-scoped operator credential. The gateway forwards authorized
commands to the personality service over NATS. ManicPixie keeps the
connection in its main process for the desktop session.

| Milestone | Implemented behavior |
| --- | --- |
| B1 | Discover initialized bots and rooms. Fetch committed state, cursor-paginated history, and an exact transition. Historical transitions include the resolved profile and contribution telemetry from the recorded revision. |
| B2 | Select a bot, room, or historical turn in ManicPixie. Inspect facets and relationships through the existing facet explorer. Inspect history by decimal sequence even when timestamps match. |
| B3 | Edit a profile draft, choose a starter bundle, tune baselines and cross-bundle rules, and run a server preview and simulated shift. Activate with a revision check and idempotent request ID. Load an earlier document into the editor to activate it as a new revision. |
| B4 | Follow journal changes by state cursor. NATS wakeups prompt journal reads and polling fills gaps. Reconnect with a fresh snapshot when the timeline changes and clear the view when read access is revoked. |

The workspace shows the persisted active revision and the revision that
produced the displayed state. A bot acknowledgment at the reply boundary
requires the later Kryten-LLM adapter. Per-user relationship state and raw
per-reply evidence are also later milestones.

## Run the synthetic check

From `kryten-personality`, set `PYTHONPATH` to the sibling
`kryten-api-gate/src` and set
`KRYTEN_PROFILE_TEST_IMAGE=docker.io/library/postgres:18-alpine`.
The fixtures launch disposable PostgreSQL and NATS. With Podman host
networking, set `KRYTEN_PROFILE_TEST_NETWORK=host` to use a free loopback port.
Run the suite with the gateway dependencies available.

```sh
uv run --locked --with 'fastapi>=0.115,<0.116' --with httpx pytest -q
```

The operator integration exercises separate viewer and editor credentials,
signed command enforcement, equal timestamps, matching and replaced cursor
timelines, missed wakeups, access revocation, stale edits, and revision
activation and rollback. The ManicPixie suite covers its main-process
request boundary. A disposable browser profile was used to check
keyboard history selection and draft recovery at 600×480.

## Wire a test deployment

Use the [personality responder settings](../../../kryten-personality/README.md#run-the-operator-responder)
and the [gateway routes and credential settings](../../../kryten-api-gate/API_REFERENCE.md#personality).
From ManicPixie Desktop, open **Kryten**, enter the private gateway's base
URL, and use an operator credential. A profile must already be initialized
for discovery. Rotate the journal timeline identifier before opening the
responder on restored state.

C1 adds the synthetic Kryten-LLM observation and reply-disposition path.
Live shadow mode stays gated on erasure and retention. The primary bot is
the first candidate for reply guidance after the synthetic and live
shadow gates pass.
