# PRD — Vector facets for Kryten

- **Planning slot** — Sprint 27, with follow-on milestones.
- **Status** — Planned.
- **First live pilot** — Primary bot.
- **Memory ownership** — Each bot owns its facts and episodes. Both bots can use the same PostgreSQL deployment.
- **Workflow** — [Ecosystem guide](../../../AGENT-WORKFLOW-GUIDE.md) and [Kryten-LLM guidelines](../../AGENTS.md).

## 1. Outcome and scope

An operator can connect ManicPixie to Kryten, choose a bot, install and tune facet bundles, inspect a user's relationship with that bot, and explain how a reply's state and memory were selected. The active revision and observations survive a restart. The primary and secondary bots can form different relationships with the same person and can retain, correct, or expire facts independently.

The architecture draft supplies the NATS and independent-service requirements. The current ecosystem guides describe the existing one-channel, two-bot deployment and connection conventions. The [original personality specification](../../PERSONALITY_SYSTEM_SPEC.md) supplies the goals of separate profiles, live tuning, and prompt continuity. Its file layout, PM commands, emote settings, and timing proposals are separate from this delivery. The operator's decisions for this plan are to pilot the primary first and give each bot its own fact and episode lifecycle.

The first release uses the existing CyTube channel and operator gateway. Later work can use the same bot and state contracts for more bots, comparative dashboards, and separately scaled workers. Existing trigger, moderation, and rate-limit behavior remain compatibility requirements. Initial live guidance changes reply tone and pacing. Participation weighting is a later experiment.

## 2. User stories and release checks

| ID | Operator goal | Release check |
| --- | --- | --- |
| VF-01 | Tune one bot without disturbing the other. | Import the current personality as a baseline. Edit and simulate a bundle on the primary. Activate it, restart the personality service and both bots, and confirm both bots load their intended revisions. |
| VF-02 | Understand what changed and why. | Open a reply by ID. Identify the profile revision and state sequence used for generation. Show any related Observer transition separately with its own revision. Activate a profile during a multipart reply, then verify dispatch outcomes and the generation context. Delete a rule and check that its historical effect is still explainable. |
| VF-03 | See different relationships with different people. | Give two registered synthetic users distinct interactions with two bots. Check that observations and cached modifiers stay scoped to the correct bot and speaker, and that guest state expires with its session. |
| VF-04 | Choose what each bot remembers. | Feed both bots the same synthetic conversation. Verify their independent category budgets, correction, recall, expiry, and deletion. Expiring a fact for bot A leaves bot B's copy intact. Deployment-wide forget clears both copies and related state. |
| VF-05 | Recover safely from interrupted work. | Crash a worker after commit and before ack. Redeliver the input, restart delivery, and confirm one effect. Disconnect the client midstream and confirm it gets the missing transitions. Retry a profile activation and check its receipt. |
| VF-06 | Introduce the feature without degrading chat. | A fixed clock, seeded randomness, and stubbed providers make legacy and shadow runs comparable. Assert equivalent prompt, trigger, and memory decisions. Measure warm-path p95 with cache hits and fallbacks reported separately. Verify that broker outage or a cold relationship cache adds no synchronous Observer, extractor, or embedding calls. |

Proposed starting budgets for the staging run are **25 ms added p95** on warm reply assembly and **one second p95** from state commit to display with a local healthy gateway and one connected client. The initial baseline sortie records throughput, fixture shape, hardware, and the load used for comparison. Revise a budget before collecting the canary comparison if staging shows it is unrealistic. Release fixtures require zero mismatched bot or user records, missed erasures, duplicate transitions, and accepted facts attributed to the wrong speaker.

## 3. What runs where

~~~mermaid
flowchart LR
    R[Kryten Robot] -->|CyTube events| N[NATS and JetStream]
    L[Kryten LLM primary and secondary] <-->|Accepted observations, reply IDs, state requests| N
    P[Kryten personality service] <-->|Commands and committed changes| N
    P --> S[(PostgreSQL personality schema)]
    L --> M[Kryten memory pipeline and embedder]
    M --> F[(Separate bot fact and episode stores)]
    C[ManicPixie connected workspace] <-->|REST and live changes| G[Kryten API Gate]
    G <-->|KrytenClient| N
~~~

- **Personality service** — Create a sibling Python service, proposed as `kryten-personality`, using async Python, Pydantic, `KrytenClient`, and `asyncpg`. It owns compilation, bounded state transitions, Observer configuration and proposals, profile activation, relationships, and replay. Start with one deployable instance. Scale scoring workers independently and serialize commits per bot.
- **Kryten-LLM** — Own filtering, triggers, reply dispatch, prompt assembly, and memory policy application. Classify self-service commands and other ineligible input before adding it to either observation path. Record one pinned profile revision, room state sequence, relationship revision, and memory policy revision for each reply attempt before dispatch. The warm path reads a bounded cache scoped by bot, room, user, and revision. A stale relationship goes neutral. A service outage falls back to the last usable profile, then the existing inline persona.
- **Memory** — Keep extraction, retrieval, embedding, and retention in Kryten-LLM, using a separate fact and episode namespace per bot. The personality service supplies policy parameters. It never writes facts directly. Start with existing embedding providers and exact scoped retrieval. Benchmark any later change to the retrieval index against filtered recall quality.
- **Gateway and ManicPixie** — The gateway remains the HTTP surface. Authenticated routes translate to typed NATS commands. ManicPixie reuses the bundle browser, facet atlas, relationship editor, and Observatory. Electron main keeps the credential and connection. The renderer receives named, typed operations and scoped data through preload.

Kryten's existing personality update invokes its general configuration reload, which recreates the trigger and rate-limit components. Facet activation uses its own revisioned command and takes effect at the next reply boundary. Existing personality get/update remain available for legacy bots. The existing pgvector adapter accepts a configured table name and verifies embedder identity. Reuse this for separate fact tables before introducing a new fact backend. [Command handler](../../kryten_llm/components/command_handler.py#L434) · [Reload path](../../kryten_llm/service.py#L1191) · [PgVectorStore](../../kryten_llm/components/memory/vector_store.py#L387) · [Gateway guidelines](../../../kryten-api-gate/AGENTS.md#architecture)

## 4. State, identity, and evaluation

| Record | Key and content |
| --- | --- |
| Bot | Explicit stable bot ID, room binding, active profile revision, deployment capabilities. A process ID and display name are labels. |
| Profile revision | Bot ID and revision. Identity text, persona defaults, pinned composition, dynamics, rules, Observer settings, and bounded memory policy. Revisions are immutable. Activation changes the active pointer. |
| Room state | Bot ID and room ID. Sparse active values, dormant values for disabled facets, last effective time, and committed sequence. |
| Relationship state | Bot ID, room ID, and resolved chat user ID. Per-axis value, confidence and evidence count, observation time, and revision. A guest carries a session-scoped key. |
| Transition and snapshot | Bot ID and committed sequence. Source IDs, affected scope, profile and evaluator versions, before/after values, Observer proposal, applied deltas, firing/capping and skip reasons. Snapshot on activation and at a configurable transition interval. |
| Reply and memory decision | Stable reply or observation ID, governing revision and sequence, scoped memory record IDs, policy decision and gate result. Keep evidence references to access-controlled records. |

The first identity sortie distinguishes the source message ID, bot observation ID, reply attempt and part IDs, dispatch request ID, and trace ID. Robot's envelope UUID survives retry of the same envelope. A new frame can receive a new UUID after reconnect. Until A1 verifies a stable reconnect or history ID, historical inputs with uncertain identity stay ineligible for durable adaptation. Preserve deliberate repeats with distinct source IDs in the observation path. The existing chat deduplication can keep its reply behavior during shadow testing. Use a stable registered account identifier when available. The fallback is a tested registered name scoped to the configured room with explicit alias reconciliation. Guest and uncertain identities stay ephemeral. [Robot event envelope](../../../Kryten-Robot/kryten/raw_event.py#L45) · [Chat event model](../../../kryten-py/src/kryten/models.py#L59) · [Chat intake](../../kryten_llm/service.py#L530)

For reply evidence, record each part as dispatched, failed, unknown, or dry-run. The current SDK returns a publication request ID, and Robot can acknowledge a command without proof the channel displayed it. Use confirmed delivery only with a trustworthy correlated channel receipt. Keep unknown delivery visible for inspection and leave it out of behavioral evidence. Store the reply attempt and part IDs with the pinned revisions even if a later part fails or the profile changes in flight. [SDK send path](../../../kryten-py/src/kryten/client.py#L692) · [Multipart reply loop](../../kryten_llm/service.py#L975) · [Robot send handler](../../../Kryten-Robot/kryten/robot_command_handler.py#L345)

Initial relationship axes are familiarity, warmth, and conversational ease. For each axis, decay the current value toward neutral using elapsed time, then apply a bounded change weighted by the observation's evidential confidence and the configured signal weight. Accumulated confidence tracks independent support. Per-bot projection weights translate supported values into bounded reply guidance. The evaluator rejects unattributed, synthetic-bot-authored, or ineligible evidence under the observation policy. Cross-bundle effects retain stable keys, deterministic precedence, dormant missing endpoints, and the existing optional-alternative semantics for Any rules. Scope rules explicitly designate allowable source and target scopes. User-specific effects stay in that user's scope by default.

Use ManicPixie's TypeScript evaluator as the reference for the portable core. Compile profile fixtures into deterministic ordered definitions. Match bounds, activation of waiting links, per-rule and per-target caps, and override precedence in Python. Treat chat-specific time decay and observations as explicit, versioned adapters with their own fixtures. Give the client historical definitions and rules from the recorded revision. Current defaults or a freshly simulated LLM output cannot reconstruct what a historical reply received.

## 5. Contracts and delivery semantics

| Surface | Proposed contract |
| --- | --- |
| NATS commands | `kryten.personality.command` with `bot.list`, `state.get`, `history.list`, `profile.preview`, `profile.activate`, `state.adjust`, and `profile.rollback`. Bot-specific calls require bot ID. Preserve the ecosystem service/command/success envelope. |
| Inputs and notifications | Configurable prefixes such as `kryten.personality.input.v1.<bot_id>.observation` and `kryten.personality.event.v1.<bot_id>.state_changed`. Add reply attempt and part disposition, profile-activated, and relationship-reset types. Robot retains ownership of the existing raw event subjects. |
| Operator HTTP | A versioned gateway route group for bot discovery, bundles, current state, revisions, cursor-paginated history, per-reply evidence, and simulation. Separate mutation endpoints for profile activation, rollback, and live or relationship adjustment. |
| Live feed | Start with bounded polling of committed history. Add server-sent events after cursor semantics pass. Use NATS notifications to wake reads from the journal. Fetch state and high-water mark consistently, catch up after connecting even if a notification is missed, and use an opaque cursor scoped to bot, view, and timeline generation. Resnapshot after a restore, expired cursor, or buffer overrun. |

Event envelopes carry schema version, event and source IDs, bot and room, event time, and correlation and causation IDs. Authorize the actor and bot before checking the scoped idempotency receipt. The same key and payload return the original result, even if the active revision advanced. A key reused for a different payload or a new mutation with a stale revision yields an explicit conflict. Simulation is side-effect-free and returns diagnostics, a resolved diff, and the revision used in the preview. The client shows both the committed active revision and the last revision loaded by the bot. A bot swaps its compatible profile and state together between replies. In-flight replies keep their pinned context.

Define durability at each handoff. The producer submits accepted input off the reply path with a stable observation ID, retries with the same ID, and records whether JetStream acknowledged persistence. Track gaps before that acknowledgment, including queue saturation and producer failure. The consumer stores the validated input receipt and pending evaluation job in one transaction, then acknowledges delivery. Retries can confirm the existing receipt. A bounded worker lease handles model work separately. Malformed and expired work gets an explicit terminal disposition and a retention limit.

When applying results, lock the bot's commit row and compare the active profile, affected state versions, and erasure epochs. A stale proposal is discarded or rescored within its deadline. Record the effective time and deterministic order. Commit the disposition, state projection, transition sequence, and outbox together. Replay the recorded effects using the historical definitions. A client can fetch the journal even when a change notification is missing. The initial deployment has one command responder. Check SDK queue-group support before scaling that responder separately from scoring workers. Verify or add durable operations through `KrytenClient`, whose existing general publish and subscribe wrappers use Core NATS. [KrytenClient wrappers](../../../kryten-py/src/kryten/client.py#L441) · [JetStream](https://docs.nats.io/concepts/jetstream)

## 6. Memory isolation and migration

Personality may steer what categories receive extraction effort, which already-eligible records are ranked higher, and bot-owned retention policies. Typed policy mappings have explicit bounds. Evidence and visibility gates run independently of these knobs. Where a claim is ambiguous or consequential, verify truth, attribution, and durability before it becomes recallable. Keep source message IDs and exact supporting spans. Quote presence alone cannot establish that dialogue is factual or durable.

**Each bot has its own fact and episode lifecycle.** Reuse configured pgvector tables for the two bot-specific fact stores with separate ownership grants. Store episodes, extraction receipts, correction chains, and retention work under the corresponding namespace. Include it in queries, jobs, caches, deduplication keys, and operator requests. A bot's expiry leaves the other bot's data intact. Runtime credentials for a migrated bot only reach its assigned memory namespace. The migration job has a separate, temporary source reader. [Existing shared-store forget behavior](../MULTI_INSTANCE.md#forgetuser-semantics-in-shared-store-mode)

**Give deployment-wide forget one durable coordinator.** Register every serving sink, including legacy shared memory, bot-owned memory, and personality stores. Route the existing command, self-service, and CLI paths through one idempotent operation. The current command deletes through one bot's provider and assumes the shared store makes that deletion global. After separation, a completion receipt must account for every registered sink. Offline sinks remain pending and unavailable for the affected user's context until fenced. Scoped correction, expiry, and relationship reset remain separate operations. [Command path](../../kryten_llm/components/command_handler.py#L630) · [Self-service path](../../kryten_llm/service.py#L1259) · [CLI path](../../kryten_llm/__main__.py#L1100)

Cut over per bot using these steps.

1. **Inventory and dry-run.** Confirm the bot ID, source store scope and privileges, target table ownership, embedder model and dimension, legacy visibility metadata, and the handling of forget tombstones. Produce counts for eligible, skipped, and unverified records without exposing chat text in operator logs. Exercise this on synthetic data before using any deployment records.
2. **Stage the target.** Choose a bounded import or a fresh start per bot at deployment time. For a seed, copy eligible active rows from a consistent source snapshot, with stable import receipts and legacy provenance markers. Skip rows with unresolved identity or visibility. Preserve embeddings only when model identity and dimensions match. Revalidate the snapshot at cutover, including deletes and erasure barriers, before the target becomes readable. Record counts and checksums. Import receipts prevent retries from overwriting native edits.
3. **Fence and switch.** Fence legacy writes for the migrating bot at a durable input cursor. Finish or explicitly disposition earlier work and keep later input queued. Atomically publish the active namespace generation, then resume later work in the target. Require batches, maintenance jobs, and importers to check that generation before writes. The peer can continue writing to the legacy store. Test process failure before and after switching, an import retry after a native edit, and the first accepted batch on either side of the boundary.
4. **Operate and recover.** Normal post-cutover recall, correction, deletion, and maintenance are namespace-scoped. Disable facet-guided memory independently of the namespace switch. A behavior rollback keeps bot-owned memory. A store rollback is an explicit migration decision with reconciliation of new records and forget operations. Failed isolation checks stop rollout before either bot reads from the wrong namespace.

Capture each applicable erasure epoch when source evidence is admitted, then recheck it before committing a claim or relationship. Include evidence authored by other users about the erased person and run the same check on replay and import. A successful receipt covers facts, episodes, relationship projections, retained evidence, queued work, and caches. Preserve redacted sequence markers where a cursor must remain valid. Retain deletion barriers through the supported broker replay, import, and backup horizons. Restore those barriers before serving restored data. Require this minimum lifecycle before live shadow mode, when observation first creates durable personal state.

## 7. Client workflow and deployment gates

The connected workspace starts with a bot selector and read-only **Live**, **History**, and **Relationships** views. Adapt server snapshots and revision-scoped definitions to reusable ManicPixie visuals. Keep them outside the local scene store and use a distinct timeline keyed by bot and sequence. History identifies reply, revision, and source. Verify playback after a facet or rule is renamed or removed. The tuning workflow is **Draft → Validate and simulate → Review diff → Activate**. The operator can edit identity and profile settings, bundles, facet defaults and bounds, memory policy, relationship axes and weights, and rule conditions. Separate current state adjustments and relationship resets from changes to a default. A historical selection is read-only. A stale draft remains editable and offers a current revision to compare.

Keep the operator gateway private to the deployment. Its current flat allowlist does not distinguish read, evidence, and edit scopes. Add scoped operator credentials for the facet routes without making them valid on legacy admin routes. Check bot scope and permission when fetching history, opening a stream, or writing. Expire or reauthorize streams and carry trusted actor information over the authorized gateway-to-NATS command path. Keep credentials and raw observations out of change subjects and metric labels. Back up and restore state, outbox, and erasure barriers as part of the deployment rehearsal. [Current gateway authentication](../../../kryten-api-gate/src/kryten_api_gate/auth.py#L11)

| Phase | Primary bot | Secondary bot | Gate |
| --- | --- | --- | --- |
| Synthetic | Disabled | Disabled | Use synthetic Postgres, NATS, and provider stubs. Pass isolation, replay, restore, revision, and keyboard workflow checks. |
| Live shadow | Observe, with proposed deltas | Observe optionally, with separate state | Pass erasure, input admission, and retention tests before publishing live observations. Compare legacy and shadow decisions. Inspect attribution, repeats, caps, and scorer backlog. |
| Reply pilot | Apply bounded tone and pacing | Legacy reply guidance | Confirm VF-02, VF-03 and measured latency. Turn off reply guidance on unexpected output drift, mixed attribution, or missing state trace. Replay diagnoses against logged revisions. |
| Memory pilot | Its own fact and episode namespace with facet policy after shadow verification | Remains on its current namespace until its own migration | Pass namespace, correction, forget/replay, false durable claim and recall gates. Verify behavior rollback retains the primary's memory namespace. |
| Expansion | Service-owned opted-in configuration | Activate only after separate checks for its direct-address role | Compare bots under independent revisions. Publish operator instructions for disable, revert revision, and restart. |

The pilot exposes three separate controls. `observe` records proposals, `reply_guidance` applies bounded modifiers, and `memory_policy` applies approved extraction, recall, and retention settings. Namespace cutover is a separate recorded migration. A loss of transport or service availability leaves reply generation on the fallback path. A memory isolation or authorization failure withholds that memory context. Dashboards track lag, duplicates, retries, fallback frequency, response latency, finite-value and cap violations, recall quality, and the observed-to-applied ratio. Include bot and revision in traces while minimizing user identifiers and raw content in telemetry.

## 8. Implementation sorties

A3 and A4 have runnable synthetic verification and a documented handoff.
[Transport, evaluator, and profile implementation](A3-A4-IMPLEMENTATION.md)

The table separates the two ready-to-specify sorties from later milestones, which can span several nano-sprints. A1 and A2 have linked specs and can start in parallel. Later milestones get their own small, independently testable sorties as their dependencies land. Follow the [workflow guide](../../AGENT-WORKFLOW-GUIDE.md#phase-2-sortie-specifications).

| Milestone and sortie | Repository and work | Depends on | Acceptance check |
| --- | --- | --- | --- |
| A1 — [Ingress and identity](SPEC-Sortie-1-ingress-identity.md) | Robot, `kryten-py`, Kryten-LLM. Trace source identity through decode and dedup. Specify registered and guest keys, bot IDs, reply IDs, and event envelopes. | — | Both bot consumers refer to the same original chat input. Redelivery is recognizable, deliberate repeated text stays distinct, and uncertain identities remain neutral. |
| A2 — [Facet parity fixtures](SPEC-Sortie-2-facet-parity-fixtures.md) | ManicPixie. Build versioned synthetic bundle, compile, and transition fixtures. | — | The TypeScript reference runner generates stable outputs for pinned bundles, missing endpoints, caps, cross-bundle effects, and override order. |
| A3 — Transport primitives | `kryten-py`. Implement or verify durable JetStream publishing and pull consumption through `KrytenClient`. | A1 contract | Broker-backed test proves stable publish receipt and message redelivery across worker restart. |
| A4 — Evaluator and profile persistence | Personality service. Port the evaluator and persist immutable profiles, revisions, and active pointers. | A1, A2 | Python matches the TypeScript fixtures. Two synthetic bots pass restart and conflict tests. |
| A5 — [State journal](A5-IMPLEMENTATION.md) | Personality service. Add durable input receipts, pending jobs, snapshots, and outbox. | A3, A4 | Crash before broker receipt and after database commit. Check terminal status, one applied effect, and resumed outbox publication. |
| B1 — [Gateway reads](B1-B4-IMPLEMENTATION.md) | API Gate. Scoped reads for bot discovery, state and committed history with polling. | A5 | Viewer sees only permitted bots. Cursors and high-water marks stay consistent. Legacy keys and direct untrusted commands cannot access the operator routes. |
| B2 — [Connected inspection](B1-B4-IMPLEMENTATION.md) | ManicPixie. Read-only remote DTO adapter, exact history selection, and keyboard flow at 600×480. | B1 contract | Equal timestamps and a bot switch select the intended records. Historical rule names still render after editing. |
| B3 — [Preview and publish](B1-B4-IMPLEMENTATION.md) | Personality service, API Gate and ManicPixie. Compile a draft, simulate, activate or roll back, and show the active and recorded revisions. Reply-boundary acknowledgment follows with the bot adapter. | A4, B1, B2 | A stale edit preserves its draft. Retry of a lost successful response returns its original receipt after an intervening edit. |
| B4 — [Live stream](B1-B4-IMPLEMENTATION.md) | API Gate and ManicPixie. Stream committed history changes with bounded polling fallback. | B1, B2 | Test a commit during connection, missed or reordered notifications, revoked access, and resnapshot after restore. |
| C1 — [Synthetic shadow path](C-IMPLEMENTATION.md) | Kryten-LLM and personality service. Produce eligible observations and reply/part dispositions. | A1, A5 | Replay multi-user and long synthetic chats. Check baseline equality, exact source linkage, stale scores, and partial dispatch outcomes. |
| C2 — [Relationship evaluator and reply adapter](C-IMPLEMENTATION.md) | Personality service and Kryten-LLM. Add weights, confidence, elapsed-time decay, and pinned cached context. | C1 | Isolate users and bots. Race a slow proposal against activation or reset. Keep pinned state through an in-flight reply. Measure warm and fallback paths. |
| C3 — [Erasure before live observations](C-IMPLEMENTATION.md) | Establish durable forget routing, legacy and personality sinks, source epochs, and restore barriers. | A1, A5, C1 | Forget wins against a delayed observation about another user, restart, stale cache and replay. An offline sink keeps the receipt pending. |
| C4 — [Primary reply pilot](C-IMPLEMENTATION.md) | Deployment and client. Observe live first, then enable bounded tone and pacing for the primary. | B3, C2, C3. B4 may follow with polling available. | VF-01 through VF-03, VF-05 and VF-06 pass. Explain an actual pilot reply via the client and rehearse disabling guidance. |
| D1 — Memory namespaces | Kryten-LLM. Stage separate facts and episodes, seed options, cursor fence, and generation-aware maintenance. Extend forget sink registry. | C3 | Per-bot expiry stays local. Erasure beats in-flight work, replay, and reseeding. A cutover interruption can be retried with the peer on legacy memory. |
| D2 — Memory policy evaluation | Kryten-LLM. Wire bounded policy inputs and grounded claim checks. Freeze baseline fixtures and run held-out comparisons. | C1, D1 | Report exact and semantic coverage, unsafe or unsupported storage, attributable false facts, and retrieval effects over repeated runs. |
| D3 — Primary memory rollout | Kryten-LLM and deployment. Run the migration checklist and enable approved policy dimensions independently. | C4, D2 | Isolated store, audit, and recovery checks pass. Secondary stays on its planned path until its own cutover. |

### Start with A1 and A2

**A1 output** — A source and reply contract with synthetic traces through Robot, the SDK, and Kryten-LLM. Record identity capability gaps and their dispositions. [Ingress and identity spec](SPEC-Sortie-1-ingress-identity.md)

**A2 output** — Versioned fixtures and a deterministic ManicPixie reference runner. Kryten's user scoping and elapsed-time decay are separate adapter checks in C2. [Facet parity fixture spec](SPEC-Sortie-2-facet-parity-fixtures.md)

### Verification inputs

Use existing [eval harness guidance](../12-eval-harness/PRD-eval-harness.md) for the baseline and compare legacy mode, facets shadowing, reply guidance, and memory-policy modes. Use synthetic authored conversations with multiple speakers, quotes and fiction, negation, corrected facts, repeated chat, long histories of unique messages, and out-of-order deliveries. Freeze a held-out set before tuning. Score exact and semantic coverage independently, with false positives, speaker attribution, shareability, retention, and forget/replay checks. Capture latency and efficacy separately for the two bot roles. Use synthetic fixtures and stubbed providers for development and QA. Any live pilot requires the deployment gates above.

### Decisions to resolve during implementation

| Decision | Owner and deadline | Default until resolved |
| --- | --- | --- |
| Stable registered account and message IDs | A1 contract review with Robot and Kryten-LLM | Ephemeral guest and uncertain identities. Hold durable relationship changes until the registered binding is tested. |
| Gateway reachability and operator rights | B1 preflight | Use the private existing gateway and implement separately tested read, evidence, and edit permissions. |
| Seed or fresh start per bot | Deployment operator before D3 | Build and test both paths using synthetic fixtures. Require an explicit selection before importing. |
| Evidence windows and pilot thresholds | Baseline evaluation before C2 and D3 | Define bounded retention and freeze the comparison methodology before scoring held-out data. |

When implementing any versioned step, update the owning repository's changelog and deployment/API documentation. The memory cutover also updates the current shared-store guidance to reflect the new ownership topology.
