# Spec — Ingress identity and reply evidence

- **Sprint** — 27, sortie A1
- **Depends on** — Repository source and synthetic fixtures
- **Parallel work** — [A2 facet parity fixtures](SPEC-Sortie-2-facet-parity-fixtures.md)
- **Requirements** — VF-02, VF-03, and VF-05 in the [PRD](PRD-vector-facets.md)

## Scope

Specify the identifiers, eligibility, and evidence boundaries at the seams between Robot, KrytenClient, Kryten-LLM, and the personality service. The deliverable is a versioned contract and synthetic examples backed by source traces. The subsequent A3 and C1 work implements durable transport and observation.

## Requirements and design

| Identifier | Authority | Required behavior |
| --- | --- | --- |
| Source message ID | Robot ingress | Stable for retries of the same published envelope. Distinct for two deliberate messages with identical text. Declare replay provenance and reject durable use of replay with uncertain source identity. |
| Bot observation ID | Kryten-LLM input adapter | Deterministically tied to target bot, source ID, and observation kind. Broker retries reuse it. Validate subject/payload bot and room before accepting the work. |
| Chat user ID | Verified upstream account or tested room-scoped binding | Resolve registered identities and reviewed aliases. Guest or uncertain bindings are ephemeral. Record the admission outcome separately from whether the bot replies. |
| Reply attempt and part IDs | Kryten-LLM reply path | Stable within one attempt across part dispatch receipts. Record the generation profile revision, room sequence, speaker relationship revision, and memory policy revision before dispatch. A later Observer result has its own revision and sequence. |
| Dispatch request and trace IDs | SDK and telemetry | Keep transport requests and tracing correlated for diagnosis. A successful Core NATS send identifies a dispatch request. Channel confirmation requires a separate trustworthy correlated receipt. |

Inspect the [Robot envelope](../../../Kryten-Robot/kryten/raw_event.py#L45), [SDK chat model](../../../kryten-py/src/kryten/models.py#L59), [LLM intake](../../kryten_llm/service.py#L530), [context deduplication](../../kryten_llm/components/context_manager.py#L328), and [multipart reply loop](../../kryten_llm/service.py#L975). Verify what the upstream can prove about reconnect and historical replay separately from retries of one envelope. Document the fallback and permitted observation mode for each missing capability.

## Implementation plan

1. Write a source trace from receipt through SDK decode and Kryten-LLM filtering, including shadow mute, ignored bot accounts, self-service, and the two existing deduplication stages.
2. Specify versioned accepted-observation and reply/part evidence examples, identifying the producer and stable key for each. Include observed source time, order, admission epoch, resolved scope, and dispositions. Separate transient telemetry from durable state.
3. Sketch the future adapter boundary before content-only deduplication affects observations. Keep existing reply routing stable in shadow, and classify forget/inspect before sending input to observation work.
4. Give A3 the stable publish/retry key and C1 the input and reply fixtures. Keep the work source-based and use invented messages and identities.

## Verification and acceptance

- [ ] A two-bot trace shows the same source ID and distinct observation IDs. Replay of one envelope preserves its observation IDs.
- [ ] Equal text in two deliberate messages stays distinct for observation. A regenerated reconnect frame without a verified source ID receives a documented non-durable disposition.
- [ ] Registered, guest, unknown, ignored-bot, shadow-muted, wrong-scope, and self-service cases each have an expected admission outcome. A forget command cannot become a relationship or memory observation.
- [ ] A multipart trace records part dispatch success, failure, unknown delivery, and a dry-run case. A profile activation during the attempt preserves the original pinned generation context.
- [ ] The trace distinguishes the generation context from subsequent Observer changes and demonstrates why the available send receipt cannot by itself confirm public delivery.

## Rollout and documentation

Use the examples to review the contract before any live producer uses it. Link producer, SDK, and handler evidence alongside each reported identity or delivery limitation.
