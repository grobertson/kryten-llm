# Ambient familiarity and passive impressions

FaxHeadroom can recognize registered participants from ordinary room conversation,
including messages addressed to other people. Silent roster presence does not count.
Existing ignored accounts, registered-user verification, source deduplication,
replay rejection, room scope, and erasure fences still apply. Reply triggers and
fact-writing policy are unchanged.

## Configuration

Merge this optional object into the existing `live_facets` configuration:

```json
{
  "ambient_relationships": {
    "enabled": true,
    "exposure_window_seconds": 300,
    "daily_credit_cap": 12,
    "exposure_change": 0.02,
    "queue_capacity": 128,
    "shadow_enabled": true,
    "shadow_interval_seconds": 60,
    "shadow_max_messages": 32,
    "shadow_context_messages": 8,
    "shadow_retention_days": 14
  }
}
```

Set `all_registered_speakers: true` to cover registered human participants using
the existing bot exclusions. Ambient observation is off by default. There is no
setting to apply passive affect: that delivery remains deliberately shadow-only.

Familiarity increments are deterministic and do not require a semantic Observer
result. A positive increment is available at most once per person every five
minutes and twelve times per UTC day. Both direct and passive contact share these
limits. Each increment is reduced as familiarity rises and as daily credits are
used, then receives the active profile's familiarity evidence weight and shift
limit. Credits survive restarts because their metadata is stored with the existing
relationship row, inside the journal transaction. Receiving attention, liking and
familiarity remain distinct: exposure never increases warmth or ease.

Set `relationshipPolicy.axes.familiarity.graceSeconds` in the active character
profile to configure inactivity grace. The pilot uses 172800 seconds (two days)
and preserves its existing 2592000-second (30-day) familiarity half-life. The
14-day profile setting belongs to warmth. Existing values and confidence both
decay toward neutral after their grace period; reply guidance also accounts for
confidence. Other relationship axes retain their existing policies.

Last-observed participation is recorded at admitted exposure events, approximately
to the exposure-window cadence for passive chat. We do not reconstruct historical
chat, infer who was present during bot downtime, or award credit for silent users.

## Background work and shadow evidence

Passive intake uses a bounded queue and performs identity/storage work outside the
reply path. At most one queued passive exposure per person/window reaches the
journal, with durable limits checked again at commit. Relationship-only journal
transitions share the existing sequence, receipts and outbox, while preserving the
room vector and quiet-turn recovery counters exactly. They never accelerate mood
recovery or fire room facet relationships.

Every roughly sixty seconds, a separate task considers up to 32 newly admitted
messages and eight preceding context messages. Direct messages provide context
without receiving passive affect proposals. No-new-message and direct-only
batches do not call the Observer. Calls have a twenty-second deadline and do not
block chat replies. The existing local Observer provider is used.

The Observer classifies behavior, target, confidence and cited messages. Code
filters neutral, ambiguous, quoted/fictional, hearsay, low-confidence, bot-targeted
and unclear-target classifications. Welcoming/helpful/supportive behavior maps to
a +0.01 proposal; hostile/exclusionary behavior maps to -0.01. Proposals must cite
the assessed author's own newly admitted messages, and cannot duplicate an
actor/axis within a batch. The store validates those constraints again.

Every retained batch is marked shadow-only. Proposed changes do not enter reply
guidance, live warmth/ease, room state, or personal fact memory. Successful batches
with no qualifying proposal are also visible in inspection. Model classifications
remain fallible: inspect this evidence before designing any affect-application
rollout. Conservative omissions are preferable to rewarding or blaming ambiguous
behavior.

Raw conversation text remains in bounded short-lived process buffers. Stored
shadow evidence consists of source references, participant epochs, model/provider,
and bounded causal explanations. All contributing subjects are checked again
after scoring and under the personality journal's bot lock at save. Erasing any
contributor removes the entire derived batch. Expired batches are withheld from
reads immediately and pruned periodically while the shadow worker is active.
The default retention is fourteen days.

Schema migrations run under the personality service's owner connection, never
the restricted LLM writer. Provision that existing writer role with only
`SELECT, INSERT, DELETE` on `public.personality_ambient_shadow`, in addition to
its existing journal privileges. Do not grant schema creation or table ownership
to the LLM. Startup/credit integration tests exercise a non-owner writer role.

## Inspection

The relationship history API remains backward compatible and adds:

- `current`: values decayed to `as_of`, last admitted participation, and the latest
  relationship sequence, independent of history pagination.
- Per-point `evidence`: contact-only/direct provenance and familiarity credit/cap.
- `shadow`: recent passive classification batches for that account, with
  `applied: false`, including windows with no qualifying proposal.

The updated Console shows current values above the historical charts, provides
account/value refresh controls, and labels passive impressions as shadow-only.
Its relationship policy editor exposes inactivity grace.

## Verification

Run the LLM suite with the companion personality source on `PYTHONPATH`. Personality
database tests support either `KRYTEN_PROFILE_TEST_IMAGE` or an explicitly supplied
disposable `KRYTEN_PROFILE_TEST_SERVER`; the latter creates and drops only randomly
named `kryten_test_*` databases. A private PostgreSQL/NATS network is used for pilot
build validation. No synthetic public chat or production memory writes are needed.

Regressions cover direct/passive shared caps, restarts, diminishing returns,
inactivity grace/decay, preserved room vectors and recovery counters, no-mention
registered-user admission, exclusions, queue overflow, Observer failure, wrong
citations, deterministic direction, uncertain/fictional evidence and erasure
during scoring. Console checks cover current-vs-historical display and escaped
shadow explanations; the packaged application has a hidden, isolated smoke test.
