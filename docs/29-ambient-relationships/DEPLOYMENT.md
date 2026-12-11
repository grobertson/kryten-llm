# FaxHeadroom ambient rollout — 2026-12-01

The pilot now runs `localhost/kryten-v2-pilot:ambient-llm-v2` (image `9e133ce73cde`)
and `localhost/kryten-v2-pilot:ambient-personality-v2` (image `f095c7321160`).
Both derive from their preceding deployed images with scoped source updates.
The pilot launcher selects these images for subsequent starts.

Profile revision 6 preserves the v6 character composition, persona, reply weights,
and existing half-lives. Familiarity gains a two-day inactivity grace period and
keeps its 30-day half-life. The profile activation compared stored relationship
and room-vector fingerprints before and after: all twelve existing relationship
records and the room vectors were unchanged. Eleven records belong to the live
room; the remaining fixture record is also preserved.

Ambient familiarity is enabled for registered participants, using existing bot
exclusions, one exposure credit per five-minute interval and twelve per UTC day,
with diminishing increments. Passive affect runs in shadow mode, batching at
roughly sixty-second intervals. It cannot apply warmth/ease or room-facet changes.
The conversation model remains LFM2 with its existing 160-second timeout and Gemma
fallback. Observation does not enable additional public replies or fact writes.

## Startup and permissions verification

The first live component check exposed an insufficient-privilege error: the LLM
writer was correctly prevented from running schema migrations. Migrations were
removed from LLM startup and kept with the personality owner. Only SELECT, INSERT
and DELETE on the new shadow table were granted to the existing writer. Schema
CREATE and table ownership privileges were not granted.

A new integration test reproduces those role boundaries, starts the complete
LiveFacets worker against a private broker/database, and verifies that an ordinary
non-mention message earns familiarity without an Observer call. It also verifies
shadow-table writes under the restricted role. After the corrected image replaced
the LLM container, broker consumer checks confirmed active polling with no pending
or unacknowledged observations. Gateway reads confirmed the feature settings and
the new current-value/shadow history fields.

## Verification evidence

- The full LLM suite passed: 1,128 tests, with 30 skipped and 14 deselected.
  Personality/ambient database integration passed: 68 tests, with two skipped.
  All 35 Console tests, typecheck and production build passed. Python formatting,
  lint and the seven changed core modules' scoped type checks also passed.
  Private PostgreSQL/NATS fixtures were removed after each integration run.
- Eight synthetic model cases covered helpfulness, exclusionary conduct, movie
  quotation, ambiguous banter, hearsay, support, neutral conversation and direct
  bot interaction. The first draft exposed direction and attribution problems.
  The revised classifier assigns behavior/target; code fixes direction and filters
  uncertain/non-interpersonal categories. Repeated probes produced a positive
  helpfulness proposal and negative exclusionary proposal, with no proposals on
  the tested quotation, banter, hearsay or neutral cases. The support case was
  conservatively omitted. This small set does not establish accuracy for live chat.
- Two hidden launches of the final Windows Console package passed its smoke test.
  The current package is available in `kryten-console/release/win-unpacked/`.
- Synthetic validation did not publish public chat or write production facts.
  Natural contact/shadow activity is inspected through aggregate journal counts;
  existing stored relationships were not reconstructed or reset.
- At final verification the consumer was actively polling with no pending or
  unacknowledged observations, and startup had no exception/retry markers. No
  natural exposure or shadow batches had arrived since activation, so validation
  of actual room behavior remains pending normal participant activity.

## Contact-only telemetry follow-up

The first natural passive turns exposed a Console compatibility bug: contact-only
telemetry omitted `contributions` and the facet-evaluation summary fields. Room
inspection assumed a contributions array and threw during rendering. Fake pilot
rooms with full telemetry did not reproduce this failure.

The Console now normalizes missing facet-evaluation fields on both live state and
exact historical transition reads, retaining all recorded vectors and contact
metadata. The journal now emits complete empty evaluation telemetry, including
zero completed passes, for future contact-only transitions. No evaluation or room
movement is introduced by this compatibility fix; stored history is not rewritten.

All 36 Console tests and both packaged smoke launches passed. The affected saved
turn 76 and then-current turn 78 were read from the real gateway with textual
reasoning and personal exposure evidence removed from the local fixture. Both
rendered through the repaired adapter, facet explorer and full Vector Observatory.
The isolated personality/ambient integration suite passed 68 tests, with two
skipped, including complete contact-only telemetry and unchanged room vectors.

The v2 images change only `kryten_personality/journal.py` from their v1 bases.
Their rollout stage is `build-contact-telemetry-v1/`, with the prior launcher and
validation record under `rollout/`. The observation consumer resumed polling;
revision 6 and room sequence/vector 78 were preserved across restart. The preceding
v1 workers remain stopped as `kryten-v2-pilot-llm-before-contact-telemetry` and
`kryten-v2-pilot-personality-before-contact-telemetry`. Reverting just this follow-up
requires stopping v2, restoring that launcher's saved contents and original mode,
then renaming and starting those v1 containers. No profile rollback is required
for the telemetry fix.

## Rollback assets

On Chandra under `deploy/chandra-1/v2-pilot/build-ambient-relationships-v1/rollout/`:

- `profile-before.json`: exact pre-feature profile document.
- `llm-before.json` and `pilot-before.py`: pre-feature config and launcher.
- `profile-verification.json`: preservation fingerprints and active policy.
- `start.json`: rollout timestamp and original file modes.

The original containers remain stopped as
`kryten-v2-pilot-llm-before-ambient-v1` and
`kryten-v2-pilot-personality-before-ambient-v1`. An additional stopped LLM container
retains the failed startup image for diagnosis.

For full rollback, stop the new workers, restore the original profile as a new
revision **using the original personality image**, clear this bot/room's shadow
batches, restore the config/launcher and original modes, and start the saved
containers under their original names. Restoring the profile first matters because
the old strict model does not accept the new grace field. Keep the additive schema;
existing relationship history is not deleted. The shadow table can remain empty
with its narrowly scoped grant. Other bot stacks were not restarted.
