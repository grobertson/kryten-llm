# Bounded portable conversation history

Agreed 2026-12-01; revised the same day to retain portable history and remove
LM Studio-specific routing. Implement explicit, reconstructable conversation
history using each provider's configured endpoint.

## Decisions and success criteria

- Only explicit FaxHeadroom mentions enter the initial pilot. Existing trigger,
  moderation, rate-limit and delivery policies still decide whether to reply.
- One session per verified person, bot and room. Other people's public messages
  remain attributed contextual data, never assistant turns.
- Prioritize continuity without material performance regression: proposed gate
  is at most a 10% p95 latency increase against matched baseline settings, no
  observed error increase, and no context-budget increase.
- Initial bounds: eight completed exchanges, ten minutes idle, one hour absolute,
  and the existing context budget. Rebuild a new session at a bound.
- Kryten owns the bounded transcript and delivery evidence. Keep current LFM2
  model, provider endpoints, sampling, timeout and fallback.

## Stages

1. Preserve current two-message prompt construction as the disabled baseline.
2. Add reconstructed history: explicit user/assistant messages,
   with latest persona, mood, relationship guidance, approved notes and media
   supplied separately on every request. Avoid repeating historical snapshots or
   duplicating dialogue already in the ledger. This stage can work with either
   Responses or Chat Completions, according to each provider's configuration.
3. Validate and deploy the provider-independent history. The LM Studio-specific
   routing experiment is retired; server-side continuation is outside this plan.

## Session and delivery semantics

Use source IDs for deduplication and bounded concurrency. Serialize each person's
session, isolate users/rooms/bots, and fence writes against profile changes,
erasure epochs and room generations. Retain only active sessions; brief restarts
can reconstruct them. Expire raw dialogue with the session.

Keep provider/model/configuration identity with the session. Rebuild history when
configuration changes, and supply the bounded transcript on fallback. The session
layer does not select or override provider endpoints.

Generation is provisional. Retain the user's admitted message, but commit only
assistant text supported by actual delivery evidence. Rejected, dry-run, unsent,
unknown and partially dispatched replies must not be recorded as fully delivered.
Do not automatically resend a public reply after delivery becomes uncertain.
If necessary, rebuild on the next turn using only observed reply parts.

Erasure removes every affected session, including derived public-context uses.
Check fences again after generation and before dispatch/commit. Session storage
uses the personality owner's migrations and narrowly scoped writer grants;
the LLM writer must never run schema migrations.

## Inspection and validation

Expose mode, session ID/age, retained turns, reconstruction/reset reason, actual
request roles, effective conversation, provider/model, usage and elapsed time in
existing prompt evidence. Preserve the existing Console and API contracts.

Tests cover reference follow-ups, corrections, attribution, user/room isolation,
source replay, bounds, expiry/restart, concurrency, fallback, changed guidance,
formatting/rejection, uncertain/partial delivery, erasure during generation and
restricted database roles. Run matched synthetic continuity/latency probes without
sending comparison replies to public chat. Enable only the scoped pilot after
checks pass; record deployment, capability results, limitations and rollback.

## References

- https://lmstudio.ai/docs/developer/rest
- https://lmstudio.ai/docs/developer/openai-compat/responses
