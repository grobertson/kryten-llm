# Wikipedia facts and trusted playback grounding

Deployed December 12, 2026 to chandra-1.local, Channel-Z V2 pilot. No Wikipedia
keyword or API key is required in chat.

Wikipedia adds production history, behind-the-scenes trivia, filming/effects and
financial context through two read-only MCP tools: search_wikipedia and
get_wikipedia_article. The broker first resolves the film/year on TMDB, then uses
only a searched Wikipedia page ID. Excerpts include article revision, source URL,
retrieval timestamp, selected sections and truncation metadata. Missing sections
remain unknown. No arbitrary URLs or write operations are exposed.

TMDB details now expose positive budget/revenue fields in USD. Zero/missing data
is unknown, not a free production. Wikipedia supplements missing figures and
preserves estimates, currency and domestic/worldwide wording. Gross receipts are
not profit. OMDb and the separate library/payment flow remain available.

## Playback issue

Recent logs consistently contained the full room title, including the repeated
RiffTrax Presents wrapper. The verified planner deliberately excluded the room
snapshot to avoid using other speakers' chat; that also excluded playback, while
ordinary chat could still see it. This explained the inconsistent title awareness.

Each request now receives a separate trusted playback snapshot with display title,
normalized lookup title and supplied year. The planner explicitly records whether
it is using playback. Explicit current-media references use this snapshot, while
ordinary dialogue pronouns retain their previous topic. Repeated commentary
wrappers and filename/year suffixes are normalized without discarding the title.
Year-only metadata never becomes a guessed movie name.

Direct current-title questions return room metadata without a model guess. Fresh
verified metadata replies may repeat without the conversational repetition filter
silencing them. A media change invalidates playback-grounded requests before a
stale factual reply is sent. This uses the existing event-updated video object;
position updates do not switch item identity. Other speakers' room text remains
excluded from lookup grounding. Cast-page continuation also retains its Cast role.

## Validation

- Automated media/playback/checkout tests: 127 passed, 1 skipped.
- Full LLM suite: 1240 passed, 30 skipped, 14 deselected.
- Changed-module Ruff and three-module typing checks passed.
- Private warm-model/real-API acceptance: 11/11 passed, including current identity,
  director, budget, gross, production, trivia, filming, Wikipedia fallback with
  primary budget deliberately hidden, year-only metadata, old dialogue vs current
  playback and a normal dialogue pronoun referring to a different movie.
- Regression tests cover a playback switch mid-lookup, complete title/year
  normalization, partial/missing article sections, API errors and currency/scope.

Runtime source: ecosystem 38909b6, LLM f06189e. Packages: media MCP 0.4.0,
LLM 0.14.0. Local wheel/container deployment, no PyPI publication.
Images: localhost/kryten-wiki-media:20261212-v2 and
localhost/kryten-wiki-llm:20261212-v2.

Protected evidence and rollback originals:

```text
/opt/Devel/Kryten-Ecosystem/deploy/chandra-1/v2-pilot/build-wiki-playback-v1/
```

Includes real-acceptance-v1.jsonl, live-wiki.log, build logs, wheel hashes and
before/pilot.py. Runtime configuration and credentials were preserved. Prior LLM
and media containers are retained stopped with the suffix before-wiki-v1. Stop
new instances before restoring the previous launcher/images; do not duplicate chat
consumers. The read-only Wikipedia candidate is stopped after acceptance.


Live Channel-Z validation passed all four exchanges: two differently worded
current-title questions returned the same complete normalized title, a named
production question used Wikipedia, and a named budget question used TMDB without
switching to the playing film. Each produced one reply within 224 characters.
Current-title responses arrived in approximately 0.2 seconds (the helper then
waits five seconds for duplicate replies). A further private real-API pronoun
follow-up after the title reply passed. Final readiness reports all ten containers.
The first readiness probe caught a transient busy-consumer polling gap; a direct
probe and full recheck passed without restarting services.
