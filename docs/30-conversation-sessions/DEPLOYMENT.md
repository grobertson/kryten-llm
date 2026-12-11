# Conversation pilot rollout — 2026-12-01

The agreed plan is [PLAN.md](PLAN.md); configuration, semantics and capability
probe limitations are in [README.md](README.md).

## Active deployment

Chandra's existing v2 pilot now runs:

| Worker | Image | Image ID |
|---|---|---|
| LLM | `localhost/kryten-v2-pilot:portable-history-v1` | `291a03346657dd131c381dbb4a7ff9cb887087f704d416facd728b0fccb9c833` |
| Personality | `localhost/kryten-v2-pilot:conversation-personality-v1` | `24bc4b18faf55ceeb51c10b499a94f1eccb38183497c3f5d6ae666785fddd28a` |

The launcher selects these images on future starts. Only the approved conversation
configuration was added: reconstructed mode, eight admitted turns, 600-second idle
limit, 3,600-second absolute limit, 128 active sessions and eight surrounding room
messages. Sessions now use each provider's configured endpoint; the original
LM Studio-specific Responses selection has been removed. The configured provider
modes, LFM2 model, 160-second timeout, all sampling
settings, Gemma fallback, autonomous replies and Observer provider settings are
preserved. History is managed entirely by Kryten.

The personality owner applied the additive session schema. The existing LLM
writer received only SELECT/INSERT/UPDATE/DELETE on the new table, in addition to
its existing journal privileges. Its schema CREATE privilege remains false.

The rollout preserved active profile revision 6 and room sequence/vector 82.
No relationship scores or profiles were reset. Two administrative validation
checks initially triggered automatic rollback: a state read while the API was
stopped, then comparison of redacted API settings to unredacted source settings.
The corrected rollout snapshots state before stop and compares the same redacted
representation before/after. Both preceding workers were restored during those
attempts; the final validation passed.

## Initial session rollout validation

- Full local LLM suite: **1,140 passed**, 30 skipped, 14 deselected. The single
  existing warning concerns an asyncio marker on a synchronous logging test.
- Isolated database/broker integration: **85 passed**, six skipped. Includes
  restricted-role session writes, exact live-echo reconstruction, partial/unknown
  delivery, source replay, concurrency, expiry, restart, erasure fencing, public
  context invalidation and existing ambient/journal behavior. Disposable test
  databases, containers and networks were removed by the runner.
- Console: **37 tests passed**, typecheck/build passed, packaged smoke passed on
  two hidden launches. The single current package is
  `kryten-console/release/win-unpacked/Kryten Console.exe`.
- Python formatting/lint and scoped core type checks passed.
- Twelve paired synthetic endpoint requests per mode passed the small latency
  gate; the README records timings and their practical limits.
- An actual request through the deployed LLMManager recalled a supplied synthetic
  assistant turn using Responses with `store:false`. The primary provider's
  configured API remained Chat Completions. Response time was 0.511 seconds,
  total usage 68 tokens, and no public chat was sent.
- The observation consumer resumed polling. Startup checks found one readiness
  marker, no exception markers and no retry markers.
- Aggregate post-deployment session count was zero: verification of real
  mention/echo continuity and production latency awaits normal room activity.

## Portable endpoint routing follow-up

The user chose to retain provider-independent history and remove LM Studio-specific
routing. The request's `responses_provider` field, its service assignment and the
provider-manager override were removed. Each provider now uses only its configured
`api_mode`, including fallback. Existing generic Responses support is unchanged.
Session inspection reports `history_source: kryten` rather than an inactive backend
storage flag. The plan and operator documentation now describe portable history.

The targeted history/provider/pipeline suite passed **43 tests**, with twelve
existing skips; formatting and lint passed. A request through the deployed manager
recalled supplied assistant history using the configured **Chat Completions** API.
No public synthetic message was sent. The observation consumer resumed polling,
startup had no exception markers, and profile revision 6 and sequence/vector 86
were preserved. The configuration file was byte-for-byte unchanged.

The follow-up stage is `build-portable-history-v1/`, retaining the five-file source
patch, image recipe, rollout script and `rollout/validation.json`. Its restricted
`rollout/pilot-before.py` preserves the prior launcher and original mode. Only the
LLM container was replaced; personality, schema and session rows were retained.
The preceding LLM remains stopped as
`kryten-v2-pilot-llm-before-portable-history`. Restoring that container/launcher
would undo just this routing removal. The original full-feature rollback assets
below are also retained.

## Original rollback and audit assets

Remote stage:
`/opt/Devel/Kryten-Ecosystem/deploy/chandra-1/v2-pilot/build-conversation-sessions-v1/`.

It retains the scoped source archive, image recipes, disposable test runner and
integration log. `rollout/` is restricted to its owner and contains the original
`pilot-before.py`, `llm-before.json` and `validation.json` with original modes and
preservation checks. Original configs are private because they contain credentials.

The preceding containers remain stopped as:

- `kryten-v2-pilot-llm-before-conversations`
- `kryten-v2-pilot-personality-before-conversations`

To revert, stop the new workers, clear only this pilot bot/room's rows from
`personality_conversation_session` under the owner connection, restore the saved
launcher/config and modes, then rename/start the saved workers under their normal
names. Clearing transient dialogue matters because the previous personality image
does not know to erase that table. Keep the additive schema; no profile rollback
or deletion of relationship history is needed. Simply disabling the feature also
requires a service restart and cleanup of its transient session rows.
