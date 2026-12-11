# Phase C synthetic verification

| Milestone | Result |
| --- | --- |
| C1 | The ordinary chat handler has an injected shadow producer. Its separate source admission preserves deliberate repeats. Accepted observations and multipart reply dispositions cross disposable JetStream and persist in PostgreSQL. Shadow runs preserve legacy prompts, sends, and memory calls. |
| C2 | Scoring commits per-user familiarity, warmth, and ease under the same lock as room state. Axis confidence and value decay with elapsed time. Reply generation uses a bounded background cache and keeps its pin through all parts. A bot-scoped NATS request reads an atomic snapshot, and replies use the legacy prompt on a cache miss. |
| C3 | The durable coordinator preserves independent sink receipts, including overdue or unavailable sinks. The personality sink scrubs observations about the subject, redacts dependent room projections, and rejects pre-erasure evidence. A room erasure invalidates the previous operator cursor. The tested restore path replays a ledger kept outside the restored schema. |
| C4 | The synthetic rehearsal exercises a primary with guidance, a secondary with separate state, a mid-reply profile activation, and disabling guidance. ManicPixie can inspect a known attempt ID with an operator credential granted `read` and `evidence`. The reply's pinned revision and Observer transition remain distinct. |

## Verify in disposable services

From `kryten-llm` use the existing virtual environment and run:

```sh
uv run --no-sync pytest -q tests/test_facet_evidence.py tests/test_facet_runtime.py tests/test_phase4_integration.py
```

From `kryten-personality`, set `PYTHONPATH` to the sibling Kryten-LLM checkout
and `kryten-api-gate/src`. Set `KRYTEN_PROFILE_TEST_IMAGE=docker.io/library/postgres:18-alpine`.
The test fixtures start their own PostgreSQL and NATS. For Podman host network mode
set `KRYTEN_PROFILE_TEST_NETWORK=host`.

```sh
uv run --locked --with 'fastapi>=0.115,<0.116' --with httpx --with emoji --with jinja2 pytest -q
```

The relay uses SDK 0.18.1 from the sibling `kryten-py` checkout. The standard
Kryten-LLM startup remains on its legacy path. It has no configuration switch
for synthetic identity fixtures.

In a local 10,000-call microbenchmark per path, the synchronous cache pin had
a p95 of 0.6 µs on a hit and 0.5 µs on repeated cold fallback. The measurement
covers only lookup and scheduling on the reply path. JetStream persistence,
NATS snapshot loading, and model latency have separate budgets.

## Gates before a live pilot

1. Bind live messages to a tested room-scoped account identity with durable source
   provenance through reconnect. Detect evidence about other registered users and
   capture their epochs before publishing. Guest accounts and uncertain events
   receive the baseline behavior. Attach an attributable scoring source with an
   approved retention window. The synthetic scorer uses fixture signals.
2. Configure the tested bot-scoped NATS context loader on the running bots and wire
   room erasure invalidation across processes. Measure full warm and fallback latency
   on the deployment before activation.
3. Route authorized CLI, command, and self-service forget through the durable ledger.
   Add write and read fences for the serving legacy memory and retained broker and
   evidence stores. Establish the retention and restore horizons and keep the ledger
   outside the restored data. A missing or offline sink keeps an operation pending.

## Controlled FaxHeadroom trial

The Chandra pilot uses an isolated JetStream bus, PostgreSQL, and ledger.
`tests/eval/fax_shadow_trial.py` accepts a fresh 12-character hexadecimal slate.
The approved ChannelZ sender then posts the exact generated stimulus in channel-z.
When the message omits rank, the trial verifies that sender against Robot's
current user state. It enrolls one exact message and keeps reply generation in
dry-run. The worker queries the active profile, records bounded Observer deltas,
and links the disposition to its committed turn. The `--appreciation` stimulus
exercises per-person warmth.

Pass the mounted FaxHeadroom configuration with `--config` and provide the
pilot personality database through the deployment environment. Run
`--resume` with the same slate to use its recorded receipt. For the trailer
fixture, `--resume --approve-fixture` authorizes the known test fact with its
exact source quote, then probes recall using that stored record.

This trial verified real Robot ingress, a reply receipt, two committed shadow
turns, per-person warmth, a quote-backed fact, and same-quote readback through
the Console gateway. A separate invented account verified both erasure sinks
and blocked replay with the old epoch.

## FaxHeadroom runtime

Normal `kryten-llm` startup supports the optional `live_facets` settings.
The deployment installs the matching Kryten Personality and SDK packages.
Set the bot and room IDs, exact enrolled speaker handles, input and change
stream names, a pull consumer, and a private subject prefix. Provide a
separate Observer model configuration. The two DSN environment settings name
the state-store writer and independent erasure-ledger reader credentials.
Runtime changes to these bindings take effect on restart.

The worker enrolls fresh direct addresses from configured speakers. It checks
Robot's user state when a chat event omits rank. The same sender, timestamp,
and text yield the same source ID across bridge retries. Raw scoring input is
kept briefly in bounded process memory. Lost input after a restart receives a
failed scoring outcome. The Observer returns named change levels, which the
service maps to capped numeric deltas.

Enable `recall_enabled` to load approved facts for enrolled speakers who
ask a personal recall question. The query reads the latest active revisions
in the current bot and room, limited to facts about that speaker. A pending
erasure withholds recall. A reply that uses these notes records the memory
policy on its reply receipt. FaxHeadroom uses live facet guidance for the
enrolled ChannelZ account. Public mention replies use the separate
`ignored_users` setting.

Set `live_facets.fact_recording` to enable automatic admission of durable
first-person facts from registered accounts in the configured room. This
setting runs independently of reply triggers and applies only to fresh live
traffic. It requires discovery and verification models. Each saved fact
includes a source message ID and an exact quote from the same speaker.
Erasure fences and subject epochs guard writes during verification. The
background queue bounds the number and age of messages awaiting analysis.

The pilot's `ignored_users` omits FaxyBrown and VHSOracle from replies.
The recorder also excludes ZcoinBank, heist commands, standalone movie
quotes, and dialogue explicitly marked as fictional. Its database role may
insert approved memory records and read retention and epoch rules.


## FaxHeadroom baseline and prompt inspection

The versioned `presets/faxheadroom-v1.json` defines the film-club host voice,
behavior rules, and a 240-character target. Apply it as the service's
`personality` configuration. Prompt timestamps use Pacific time, including
daylight saving changes. Windows installations require the timezone data
dependency declared in the project.

The command handler retains complete system and user messages for its
latest 100 responses in memory. Console can inspect these through the
gateway's evidence-scoped `/bots/{bot}/prompts` and
`/bots/{bot}/prompts/{correlation_id}` routes. Both require `room_id`.
Configure `personality_llm_subjects` in the gateway to map the bot ID to its
LLM command subject. The LLM checks the bot and room on those requests.
Restarting the service clears its response buffer.

## FaxHeadroom context and voice revision

The earlier context and voice pilot used presets/faxheadroom-v2.json. This station-announcer
persona has a 210-character target and original comic examples. The v1
preset remains available for comparison. The change was informed by the
system and user messages captured for the same directed question to FaxyBrown
and FaxHeadroom.

Enable both context.include_video_context and context.include_chat_history.
The pilot uses a 30-message live buffer, max_chat_history_in_prompt=30,
and context_window_chars=12000, with explicit video and chat-history
providers. Its default generation provider keeps temperature 0.8 and
permits 256 completion tokens. The service loads the current title at
startup and handles media changes and playback updates.

Media reads bind to the playlist KV owned by Kryten-Robot through
get_kv_store. Missing media state leaves the title unavailable. The
persona instructs the model to acknowledge that condition. The live prompt
inspector exposes the actual title, conversation, and any approved memory
notes injected for each response.


## FaxHeadroom v3 emotional continuity

The active bot profile owns its persona, 15 installed facets, and per-person
relationship policy. The personality preset is presets/faxheadroom-v3.json,
with the portable profile in presets/faxheadroom-v3-profile.json. Import
presets/faxheadroom-facet-bundles.json through Console's facet library to
reuse the three packs.

The broadcast pack defines bravado, vanity, glitch pressure, and verbal
velocity. The editorial pack defines playfulness, satirical bite, media
skepticism, and curiosity. The social pack defines warmth, frustration,
empathic attention, and callback impulse. The profile also includes mental
clarity, confidence, and anxiety. Six bounded rules connect these packs,
including empathy softening satire and frustration raising glitch pressure.
Inactive endpoints remain governed by the portable relationship resolver.

Set live_facets.all_registered_speakers=true to accept registered direct
addresses throughout the bound room. Existing allowlist behavior remains
available when that flag is false. Set live_facets.ignored_speakers for
state-scoring exclusions. Robot registration, freshness, erasure epochs,
and pending-erasure fences guard admission. The pilot excludes FaxyBrown,
VHSOracle, ZcoinBank, and its own account from state scoring.

The Observer scores warmth and conversational ease from supported cues.
Familiarity accumulates a small weighted increment for a registered direct
exchange containing at least five words. Each relationship axis has an
independent half-life, evidence weight, maximum shift, and reply influence.
The current actor's relationship is read with the active profile and room
state before a reply. The read has a 350 ms bound and supplies an immutable
generation revision. The active profile's systemPrompt controls the
response persona, including changes activated through Console.

Explicitly configured decayRate and graceTurns now drive recovery on quiet
turns. The pilot uses a 12 percent pull toward baseline after two quiet
turns. Quiet counters persist in transition telemetry and survive process
restarts. Telemetry retains Observer deltas, recovery deltas, rule effects,
and short causal reasons. Console labels recovery and shows these reasons.

The pilot uses Gemma for Observer scoring following repeated synthetic
trials. Its output schema requires affect fields and restricts proposals to
installed facet keys. Each facet receives one bounded proposal. The scoring
instructions distinguish the bot's behavior from the speaker's condition.

Enable live_facets.contextual_recall for callbacks outside explicit recall
questions. Retrieval uses simple PostgreSQL text matching against active,
unexpired facts solely about the current speaker. A callback attempt reserves
an in-memory three-minute cooldown before I/O, and supplies at most one
matching note. Explicit personal recall bypasses that cooldown and can return
up to six notes. Pending erasure and erasure accepted after the source message withhold notes.
Restarting the LLM clears the callback-attempt cooldown.

The synthetic conversation fixture is
tests/fixtures/faxheadroom_evolution.v1.json. The private in-memory runner
tests/eval/fax_evolution_trial.py compares static and guided replies without
publishing channel events or writing production memory. It supports repeated
runs, an Observer-model override, and scoring-only mode. Reports checkpoint
each completed turn and include model choices and hashes for the fixture,
profile, scorer, and state evaluator. These conversations are a tuning set.

Live ChannelZ checks confirmed profile revision 2, an approved-memory
callback, a committed 15-facet Observer transition, and a follow-up reply
pinned to the prior room and relationship sequence. The second reply
suppressed repeated memory notes within the cooldown.


### FaxHeadroom warmth and media honesty

The v4 presets preserve all 15 facets and existing cross-bundle links.
Character baseline overrides reduce satirical_bite from .58 to .28 and
raise social_warmth from .48 to .68 and empathic_attention from .38 to .62.
Existing room values and relationship history are retained, with configured
recovery moving toward the new baselines. Persona instructions immediately
make humor optional, prioritize sincere acknowledgment, and drop performance
for distress.

PromptBuilder appends media honesty instructions for active-profile, template,
and fallback paths. Playlist metadata cannot establish plot, cast, scene, or
quality claims. Quoted chat jokes and leading questions are unverified.
Unsupported questions require an admission of uncertainty without a fabricated
punchline. Missing titles in supplied media records are explicitly labeled.
This is prompt conditioning, not a deterministic factual verification engine.

The synthetic tuning corpus tests/fixtures/faxheadroom_grounding.v1.json and
private runner tests/eval/fax_grounding_trial.py exercise eight cases twice
against Gemma at temperature .8, including legacy comedy cues. Early trials
exposed speculative comparisons and missing-title ambiguity; the revised
16-response run avoided invented film specifics and gave warm thanks/support
responses. This small tuning set does not establish a general accuracy rate.
The runner checkpoints exact prompts and responses for manual review.

Deployed image fax-warmth-v4 activated profile revision 3. A public ChannelZ
probe confirmed the bot acknowledges it receives metadata and chat without
visual access. The 10-second cooldown, 180/hour cap, ignored accounts, memory
settings, and other bot services were preserved. Rollback config/profile and
the stopped prior LLM container are retained on chandra-1.


The subsequent Max-inspired persona, four portable bundles, 19-facet composition, prompt-order correction and live verification are documented in [FAXHEADROOM-V5.md](FAXHEADROOM-V5.md).

The subsequent Observer semantic-payload fix, continuity trials, incoming-delta guard and outstanding calibration experiments are recorded in [FAXHEADROOM-CONTINUITY.md](FAXHEADROOM-CONTINUITY.md).
