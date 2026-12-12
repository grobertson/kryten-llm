# Natural requests and library follow-ups

The December 11 rollout's narrow keyword gate prevented natural requests from
reaching the classifier. Follow-ups without the bot name were discarded, and
queue intent could be lost when the model reinterpreted a selection. Chat history
also showed opinion questions (including "top 3 movies of all time?") incorrectly
searching the library as if the whole question were a title.

The fix classifies admitted bot mentions without that keyword gate, supplies
concrete intent examples, and distinguishes opinions/factual TMDB questions from
catalog availability. The verified TMDB planner also receives all explicit
mentions, rather than requiring a second lexical media-query gate.

Per-user/bot/room choices last five minutes. Exact numbers, ordinal choices and
referential requests such as "queue it" are processed deterministically while a
choice is active, including without repeating the bot name. Registration,
freshness, erasure admission and context fences still apply. Selecting from a
queue request retains queue intent; selecting from a search remains read-only
until queueing is requested. Neither route authorizes a payment: the confirmation
code is still required. State is bounded, in memory, and expires on restart.

Six private real-model probes passed against the warm deployed Gemma provider,
with MCP mocked: natural search, natural queue, both observed opinion patterns,
a factual director question, and collection availability. Automated tests cover
multi-turn search/select/queue, queue/select, cross-actor/room isolation, expiry,
confirmation forms and actual intake before mention/cooldown handling. Full LLM
suite: 1205 passed, 30 skipped, 14 deselected; two additional intake parameter
cases passed in the targeted rerun. No production payment is authorized for tests.

Image: `localhost/kryten-checkout-llm:20261211-v3`. Evidence and the prior launcher
are retained under pilot `build-library-followups-v3/`. The stopped v2 container
is retained for rollback. Intent/tool logs include source IDs and operation/status
only, without credentials, balances or raw chat content.


Live Channel-Z validation passed all five steps: natural availability question,
bare `1` selection, bare `queue it`, cancellation and status. Each received exactly
one reply within 224 characters. Selection, queue quote, cancel and status took
under one second to receive a response (the helper also waits five seconds for
any duplicate replies). The quote was cancelled; no confirmation was sent and no
production test charge was made. All ten pilot containers passed readiness.
