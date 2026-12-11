# Ambient relationship evidence

## Agreed behavior

Observe registered human participants throughout normal room conversation, using
existing bot exclusions and identity/erasure fences. Count visible participation,
not silent roster presence. Familiarity grows with repeated exposure over days,
with diminishing returns and bounded daily credit; it fades over weeks. Familiarity
and liking remain independent. Passive warmth/ease recommendations start in shadow
mode. Existing relationships and reply frequency must be preserved.

## Delivery

1. Add opt-in ambient settings and a bounded background intake queue. Keep direct
   mention/reply eligibility unchanged. Familiarity uses deterministic journaled
   exposure credits shared by direct and passive contact, with one credit per
   five-minute period and at most twelve per UTC day. Persist credit metadata in
   the familiarity axis so restart/replay cannot reset limits. Apply diminishing
   returns as familiarity and daily credit count increase. A two-day inactivity
   grace period is configurable; retain the current profile's familiarity half-life.
2. Add relationship-only journal transitions. Preserve room vector and quiet-turn
   counters exactly; retain the existing sequence, receipts, outbox and erasure
   machinery. Familiarity does not require an LLM result. Observer failures on a
   direct message still allow its exposure credit.
3. Batch bounded conversation context for passive scoring every sixty seconds.
   Proposals must cite previously admitted messages from the author being assessed.
   Direct exchanges may provide context but do not get passive warmth/ease proposals.
   Treat quoted dialogue, ambiguity, hearsay and victims of hostility conservatively.
   Store proposals separately; never apply shadow changes to relationship axes or
   room mood. Check all contributing subjects' epochs again when saving. Erasure
   removes a whole affected batch, including derived proposals.
4. Extend relationship history additively with current decayed values, observation
   provenance and recent shadow proposals. Show these in the operator console with
   shadow labeling and separate historical measurements. Current reads must be
   epoch-fenced and independent of history pagination.

## Acceptance and rollout

Test no-mention familiarity, independent axes, direct/passive shared caps, restarts,
duplicate/replayed messages, source ordering, diminishing returns, inactivity grace
and decay, unchanged room vectors/counters, registered-user exclusions, background
queue pressure, scorer failure, cited authorship, quoted/uncertain cases, and erasure
during scoring. Use synthetic PostgreSQL/NATS fixtures and bounded live-model probes.
Exercise startup and passive credit under a restricted writer role; schema
migrations belong to the personality owner and new table grants must stay narrow.
Never publish test chat to the public room. Deploy additive schema/library changes
to personality and LLM together; retain previous images/config/profile for rollback.
Enable ambient familiarity and shadow scoring only on the FaxHeadroom pilot.
Leave passive affect application disabled pending inspection of shadow evidence.
