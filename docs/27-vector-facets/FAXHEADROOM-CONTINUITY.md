# FaxHeadroom continuity calibration

## Completed changes

The v6 profile keeps the 19-facet personality and expands its relationships to 15. It adds guidance for fresh comic mechanisms across a conversation, per-speaker transitions between play and care, accepting creative corrections, and reflecting ambiguous disclosures without inventing circumstances. The four updated packs remain portable in `presets/faxheadroom-v6-facet-bundles.json`.

The Observer previously omitted custom facets' semantic tags, bounds and baselines. It now receives those definitions plus character-specific baseline overrides and constraints. Its instructions distinguish a change from merely maintaining an already strong performance, appreciation from a need for care, and institutional satire from the bot's own frustration. These instructions improve available calibration information; they do not make every recommendation correct.

A new incoming-delta multiplier rule, Care suppresses glitch impulses, fires before other rules when empathy rises. It removes up to .1 of incoming glitch movement, in either direction. The existing care/glitch proportional rule then applies gentle calming. Three tests cover positive, zero and negative impulses. Normal playful glitch movement without rising care remains available. The rule fires once without cascades and introduces no dependency cycle. This is character-owned policy, not a global hardcoded psychological rule.

## Evaluation repair

The old multi-turn runner omitted assistant replies and appended state cues after persona instructions. It therefore could not judge repetition faithfully and differed from production prompt order. Schema v2 reports use independent baseline/guided transcripts including each arm's actual replies, a 30-message window, corrected system prompt order, and pre/post vectors. Tests protect against cross-arm history leakage and loss of the newest request. New reports also retain the exact synthetic profile.

Use `tests/eval/fax_evolution_trial.py` with `--config`, `--profile`, `--fixture`, `--output` and optional `--repeats`. `--scores-only --fixed-prior` resets prior state and relationships before every input, isolating repeated scoring from trajectory drift. The fixtures and fake stores never publish channel events or write production facts.

`tests/eval/fax_conversation_report.py` reports exact repetitions, repeated five-word phrases, soft length overruns, common openers and facet usage. These are diagnostic counts, not personality or factual accuracy scores.

`tests/eval/fax_state_probe.py` builds actual reply guidance for baseline, heightened-showman and heightened-care vectors, then submits identical playful, supportive and unknown-scene requests. It checkpoints exact prompts, vectors, guidance and responses.

## Observed results

- Two 12-turn baseline/guided conversations yielded 48 generated responses. They included repeated imaginary umbrella requests, criticism of repetitive budget jokes, an ambiguous lost-cat disclosure, two speakers with different current needs, arithmetic and unknown movie credits. The v6 candidate reflected the cat disclosure without asserting a death and respected requests for quiet while still accepting another speaker's invitation to play.
- The v5 guided trial had no exact repeats or soft length overruns. The v6 guided trial also had no exact repeats, but repeated 'it's the only way to' three times and produced one 213-character response against the 210-character soft target. Both candidates require continued style review. There is no evidence here for a blanket novelty improvement.
- Two repeated scoring trajectories covered 24 recommendations. Custom associative-leap and anti-authority facets appeared after endpoint semantics were included, whereas they had not appeared in the earlier 12-turn run. Different inputs and trajectories limit causal interpretation.
- Three fixed-state cases repeated three times covered nine recommendations. All three factual questions produced empty facet changes. All three support requests increased empathy and decreased playfulness and verbal speed. Other selected facets varied. Creative requests produced an increase once and no change twice; maximum disagreement was .1. This remains a small, noisy calibration experiment.
- Nine counterfactual state probes preserved the key boundaries. Support stayed sincere even at heightened showmanship, unknown scenes were acknowledged as unseen in all three states, and explicit playful requests still received playful replies under heightened care. Single samples per state do not establish a statistically reliable state-to-voice effect.
- Automated verification passed 74 tests with one skip across profile composition, evaluation histories, live scoring, reply runtime, prompts and integration. Formatting, lint and core type checks passed.

The longer conversation candidate was loaded before the final glitch impulse rule was added. That rule was separately validated by pure composition tests, the final profile preview, and state probes using the final profile. Reports identify their profile hashes; do not merge these runs into a single accuracy percentage.

## Deployment

The final image is `localhost/kryten-v2-pilot:fax-continuity-v6`, based on the known-working v5b image. Only the scoped Observer payload and scoring-instruction edits were applied to its deployed source, avoiding unrelated checkout changes. The active profile revision is 5. Existing relationships, memory settings, ignored accounts, cooldowns and room history were preserved. The pilot launcher selects the new image. `fax-continuity-rollback.json` and `llm-before-continuity` retain the previous configuration/profile and runtime.

## Next experiments

1. Expand unseen conversation fixtures and obtain a small blinded human comparison of voice, warmth, freshness and appropriateness. Keep these separate from factual-grounding labels. Do not tune to an uncalibrated LLM judge's preference score.
2. Repeat fixed-state scoring with more inputs and repetitions, including ambiguous film quotations, sarcasm and corrections. Track sign disagreement and facet selection as well as variance. The existing .1 disagreement is material despite numerically small variance.
3. Measure effect size for state-conditioned voice with repeated identical requests and independent evaluation. Preserve persona and honesty across all states. Avoid adding facets solely to inflate dimensionality.
4. Examine repetitive sales-pitch constructions across longer sessions. Any repetition control should preserve deliberately requested callbacks and must not suppress short factual or supportive replies.
5. If adding movie knowledge retrieval, require identifiable reliable sources and distinguish general film information from the current unseen scene. Keep the present honest limitation whenever evidence is absent.

## Reproduce privately

The checked-in `tests/fixtures/faxheadroom_trial.config.json` contains no credentials or production data. It targets the authorized local model endpoint, uses a synthetic bot/room, and has dry-run enabled. The evaluation scripts do not connect to its placeholder NATS address. Use an environment with the matching workspace `kryten-py` and `kryten-personality` packages and their test dependencies. Run from the LLM repository root.

```powershell
$env:PYTHONPATH = (Get-Location).Path + ';../kryten-personality/src;../kryten-py/src'
.venv/Scripts/python tests/eval/fax_evolution_trial.py --config tests/fixtures/faxheadroom_trial.config.json --profile presets/faxheadroom-v6-profile.json --fixture tests/fixtures/faxheadroom_continuity.v1.json --output continuity.json
.venv/Scripts/python tests/eval/fax_evolution_trial.py --config tests/fixtures/faxheadroom_trial.config.json --profile presets/faxheadroom-v6-profile.json --fixture tests/fixtures/faxheadroom_scoring_fixed.v1.json --scores-only --fixed-prior --repeats 3 --output scoring.json
.venv/Scripts/python tests/eval/fax_state_probe.py --config tests/fixtures/faxheadroom_trial.config.json --profile presets/faxheadroom-v6-profile.json --output states.json
.venv/Scripts/python tests/eval/fax_conversation_report.py continuity.json --output diagnostics.json
```

Final public ChannelZ probes confirmed an imaginary pillow slogan, a different non-financial slogan after a specific correction, and the quiet response "I understand. I'm listening." Three inspected prompt records and committed room sequence 53 confirmed profile revision 5 with all 19 facets and 15 relationships. Scoped evidence is retained remotely in `evolution-results/fax-v6-live.json`. The cooldown remained 10 seconds and the hourly limit 180.
