# Compact factual-answer repair

Factual replies keep the configured single-message limit, including the source
suffix. An oversized first draft now receives a dedicated editing request with
the question, previous draft and verified evidence, rather than the complete
conversation and full synthesis policy. It asks for one fact and preserves
relationships, negation, financial qualifiers and attribution.

Token-truncated drafts are rejected even when their text is short. Internal
`reply_validation` evidence records the stage, length, limit and rejection
reasons without logging raw user text. If both production/trivia drafts fail,
the application may use a whole, fitting paragraph from the verified selected
Wikipedia excerpt. It never slices the paragraph or substitutes a plot summary
for an article-specific question. An honest bounded fallback remains when no
complete requested fact fits. Public APIs and configuration are unchanged.

The live story-lookup source was preserved first in a separate baseline commit;
it matched the deployed module's SHA-256 before this change. No media MCP or
financial workflow source was changed.

Validation on 2026-12-12:

- Full suite: 1,253 passed, 30 skipped, 14 deselected.
- Targeted media suites: 72 passed.
- Black and Ruff passed; Black also normalized existing formatting in
  `conversation_sessions.py` without changing behavior.
- MyPy completed against the deployed dependency source checkouts. It reported
  the same 25 baseline errors in seven files outside the changed media-answer
  logic; there were no errors in `verified_media.py`.
- Private IQ4 integration: all 34 media/Wikipedia/playback/library-mock cases
  passed, with p95 model latency 3.6347 seconds. No purchase was submitted.

Private controlled draft evidence and integration results are retained on
chandra-1 under `/opt/kryten-model-upgrades/qwen35b-quality-20261212/compact-v1`.
