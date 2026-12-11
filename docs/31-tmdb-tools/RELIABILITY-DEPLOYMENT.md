# TMDB verification rollout — 2026-12-11

The [agreed plan](RELIABILITY-PLAN.md) is implemented and deployed on Chandra.
[Configuration and behavior](README.md) describe the opt-in verified mode.

## Active configuration

The media path prefers `fast-fallback` (Gemma 4 26B A4B), with qualified `local`
E4B fallback. Ordinary conversation retains E4B-first routing and all existing
provider settings. AtomicChat Qwen was tested privately and is not enabled as a
media fallback. The warm model stack and nginx routes were not modified.

Verified mode permits four MCP calls, five seconds per MCP call, twelve seconds
per model attempt, and 45 seconds for verification overall. This starts after
existing intake/context work. Ordinary requests classified as non-media retain
their original request and timeout. Answers reserve room for `(TMDB)` and are
limited to one message of 224 characters, including attribution.

The full conversational persona encouraged E4B to append speculative riffs.
Factual synthesis therefore uses a compact dedicated prompt with the bot's name.
Normal conversations keep their existing persona. One bounded rewrite handles
length/formatting or obvious speculative asides; facts are never cut through to
fit. Missing/ambiguous identifiers produce a short clarification.

| Worker | Image | Image ID |
|---|---|---|
| LLM | `localhost/kryten-v2-pilot:tmdb-reliability-v2` | `ac23c8f78b80a9ecd01ee2cf1291469d8687b63a1362604653d982d1cc55a04b` |
| MCP | `localhost/kryten-media-mcp:tmdb-reliability-v2` | `cb722d8793fb407163f8b9ad8e3f72e7aadeea9110b9d3cd959c16bc1a8fc3f8` |

Only these two workers were replaced. The launcher selects the images on future
starts. Before/after checks preserved every settings section except `media_tools`,
profile revision 6, and room sequence/vector 5215. Normal activity and authorized
tests subsequently advance state as usual. No database migration or fact-memory
import was performed.

## Observed live acceptance

Four questions were posted as registered SaveTheRobots. Its independent robot
connection did not publish duplicate NATS events. Each test observed its incoming
echo and exactly one FaxHeadroom reply, then correlated that reply with its exact
retained prompt and successful MCP calls.

| Case | Correlation | Calls | Reply characters | Verification time |
|---|---|---|---:|---:|
| Muay Thai Giant rundown | `msg-8869a3f30b56` | search → details | 223 | 11.65 s |
| Muay Thai Giant editor | `msg-13712f0f6b21` | search → details → credits | 51 | 10.29 s |
| Ambiguous The Thing | `msg-f5a4dec13d78` | search → clarification | 101 | 8.87 s |
| Severance S1E9 director | `msg-b9c6c6c7e423` | search → episode details → credits | 57 | 10.53 s |

The movie answer included release date, Action/Comedy genres, 92-minute runtime,
and a useful plot summary. The editor answer named Nonthakorn Thaweesuk; the episode
answer named Ben Stiller. The ambiguous title prompted for year/version without
fetching an arbitrary match. All live classification stages used Gemma 26B; the
clarification was application-generated.

The credential is retained in a 0600 file in the pilot's protected `credentials/`
directory for future authorized validation. It was not printed, embedded in source,
copied into images, or sent to a model. The test connection is closed. No admission
policy changed: the pilot already admits registered speakers through
`all_registered_speakers`.

## Other verification

- Final focused suite: **63 passed**. Covers original mode compatibility, actual
  MCP HTTP/SDK, complete-credit filtering before pagination, role aliases,
  seasons/episodes/guests, privacy cancellation, deadlines/fallback, per-person
  references and bounded factual replies.
- Final full LLM regression suite: **1,177 passed**, 30 skipped, 14 deselected.
  The existing synchronous logging test has an asyncio-marker warning. The full
  log is preserved in the remote stage.
- Ruff and Black pass on the new client/tests and MCP sources. Mypy passes on the
  new client module with imported libraries skipped.
- Initial private eight-case comparisons passed on all three models. Expanded
  ten-case comparisons passed 10/10 on E4B, 9/10 on Gemma 26B with one deadline/queue
  timeout, and 7/10 on Qwen. Qwen missed short-answer and named-episode cases and
  remains outside production media routing.
- The per-attempt deadline was added to leave fallback time when the primary is
  slow. Final private probes with the full persona input passed: rundown, editor,
  named episode, and deliberately unreachable primary with a sourced E4B answer.
- Source hashes match four LLM files and six MCP paths (installed and `/app`).
  Both images pass dependency checks. Three-tool SDK discovery/ping succeeds;
  unauthenticated MCP returns 401.
- MCP remains nonroot/read-only with no published host port. The existing pilot
  boot-service health check passes. The staging worker is removed.

Named episodes are resolved within the returned page of an identified season;
otherwise the bot asks for the episode number. Pagination and credit totals make
omissions explicit. Ratings, streaming availability, recommendations, images,
arbitrary web lookup and playback controls are outside this implementation.

## Operational record and rollback

Remote stage:

`/opt/Devel/Kryten-Ecosystem/deploy/chandra-1/v2-pilot/build-tmdb-reliability-v2/`

It preserves source archives, recipes, tests/probes, comparisons, source hashes,
`runtime-validation.json`, `live-acceptance.json` and `final-validation.json`.
Protected `rollout/` holds the previous launcher/config and rollout validation.
Build exclusions cover all `rollout*` directories.

The first rollout lacked write permission on the root-owned config. Previous
workers were restored immediately. The rollout now requires root and checks write
access before stopping workers. The corrected rollout succeeded with zero startup
error types and an actively polling observation consumer.

Previous workers remain stopped as `kryten-v2-pilot-llm-before-tmdb-reliability-v2`
and `kryten-v2-pilot-media-before-tmdb-reliability-v2`. Restore that pair and their
configuration/launcher, keeping the new pair preserved but stopped:

```sh
sudo -n python3 /opt/Devel/Kryten-Ecosystem/deploy/chandra-1/v2-pilot/build-tmdb-reliability-v2/tmdb-v2-rollback.py
```

Other pilot services, warm models and webqueue remain untouched.
