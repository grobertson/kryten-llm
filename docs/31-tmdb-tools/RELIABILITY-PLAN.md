# Reliable TMDB answers for FaxHeadroom

Agreed 2026-12-11. Automatically verify factual media requests using Gemma 26B
first, while preserving one public reply of at most 224 characters, including
attribution. Cover movies, TV series, seasons, episodes, and searchable credits.

Status: implemented, deployed, and validated in four real Channel-Z exchanges.
See [deployment evidence and rollback](RELIABILITY-DEPLOYMENT.md).

## Orchestration

- Add opt-in `verified` mode; retain existing model-directed mode by default.
- Extract and strictly validate title/type/year, season/episode, requested facts,
  and credit filters. Resolve references from admitted per-person conversation;
  clarify ambiguity. Allow one JSON repair, including one enclosing JSON fence.
- Kryten executes search and relevant details/credits directly. Never depend on
  the model volunteering native tool calls. Only IDs found in the current search
  can be used. Numbers must come from user/context or verified TMDB metadata.
- Prefer facts to speculative commentary. Reserve attribution space, allow one
  shortening pass, and enforce one short answer without changing ordinary routing.
- Preserve erasure/profile fences, delivery evidence, relationships and portable
  history. Tool data stays provisional and is never automatically personal memory.

## MCP data

Preserve search/details interfaces, extend details with optional season/episode
selectors and bounded paging, and add searchable full credits with name/character
and job filters. Filter complete upstream credits before paging; expose totals and
truncation. Normalize movie, aggregate series/season, episode and guest credits.
Include full useful synopsis, runtime, genres, original title and production,
country/language data. Project relevant fields into the evidence budget instead of
discarding whole oversized results. Keep fixed upstream URLs, private credentials,
bounded responses, authentication and caching.

Pilot limits: four MCP calls, 45-second total workflow deadline, 6,000-character
evidence budget. Record classification, selection, calls, omissions, provider and
failure reasons. Prefer Gemma 26B; qualify E4B before media fallback. Benchmark
AtomicChat Qwen privately without changing ordinary production routing.

## Validation and deployment

Reproduce Muay Thai Giant without requiring a second "search" request. Cover
long-tail credits, ambiguous versions, no-results/errors, personal recall and
greetings, per-user follow-ups, season zero, episodes/guests, missing numbering,
bounded output, deadlines, and erasure during retrieval. Run regression suites and
the same private model acceptance cases. Deploy backward-compatible MCP first,
then the pilot client/config with previous workers/config retained for rollback.

Use the existing pilot stream to observe four paced live questions as SaveTheRobots:
general movie facts, a specific credit, ambiguity and an episode. Reuse credentials
if present; otherwise obtain the account password before authentication. Respect
normal rate limits, write no synthetic personal claims, and record confirmed
delivered replies, timing and rollback. Do not reboot or change warm-model services.
