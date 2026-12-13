# Facet observer and Console playback repair — 2026-12-13

The live observer backend accepted `response_format` but did not enforce its
schema. A private reproduction with the actual active profile and synthetic
appreciation returned `changes`/`new_value`, rather than `facets`, `warmth`,
`ease`, and `confidence`. Strict assessment validation rejected that result.
The direct-contact fallback deliberately preserved exposure/familiarity while
applying no global facet deltas. Production logs repeatedly reported this
fallback and failed passive shadow batches.

Version 0.14.2 includes the complete output schema in both direct and passive
prompts, retains native structured-output settings and strict validation, rejects
token-truncated direct assessments, and logs failure types without chat contents.
No absolute-value conversion or artificial facet movement was introduced.
Passive impressions remain shadow-only; ordinary exposure is still relationship
contact, not an automatic change to global personality. Existing failed turns
are retained as recorded rather than fabricated retrospectively.

The exact deployed image produced valid direct deltas (`social_warmth` and
`empathic_attention`, each +0.04) and a valid passive helpfulness proposal using
synthetic messages, without altering real relationships. All ten pilot containers
passed readiness after the LLM-only deployment. The existing configuration,
databases, profile and IQ4 backend were preserved.

Validation: 1,253 Python tests passed, 30 skipped, 14 deselected; Black and Ruff
passed. MyPy reports the same 25 pre-existing errors across seven files.

The Console independently restricted its Observatory to 40 transitions from the
already-loaded history page. It now offers windows of 40, 200, 1,000 and 5,000
turns, fetches earlier history pages automatically, deduplicates identities,
checks pagination progress, honours cancellation and keeps revision boundaries.
State requests retain the existing four-request concurrency bound. Observed
history statistics are shared and replay details use a lazy 256-turn cache,
avoiding eager quadratic history rescans. Default window: 200 turns.

Console validation: 39 tests passed, including 2,000-turn paging, cancellation,
stuck cursors and equivalence of cached observed extrema/touch counts. Typecheck,
production build and Windows packaging passed. Packaged smoke passed twice with
an isolated test profile. The executable is:

`D:\Devel\Kryten-Ecosystem\kryten-console\release\win-unpacked\Kryten Console.exe`

The Console checkout had no commits and all existing source was untracked before
this task. Its changes are on `fix/facet-history-window`; unrelated source was
not committed as a new baseline. Original edited UI files are backed up under
`.work/facet-repair`. The observer fix is merged/published on kryten-llm main.

Host deployment evidence and protected launcher backup:
`/opt/kryten-facet-repair-20261213`.
