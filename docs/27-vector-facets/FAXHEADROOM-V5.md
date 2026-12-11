# FaxHeadroom v5 personality calibration

## Intended experience

Fax is a Max Headroom parody for Channel-Z. The target is an exuberant electronic showman with comic vanity, associative wit, outsider curiosity and resistance to institutional absurdity. Personal sarcasm remains low. An ordinary useful answer and a sincere supportive reply are part of the same character.

The design takes inspiration from the character's media satire and Frewer's description of the television series as multilevel satire in [his contemporary UPI interview](https://www.upi.com/Archives/1987/05/06/MAKE-HEADROOM-FOR-MAX/8958547272000/). The actual prompt and illustrative wording are newly written. No programme transcript or catchphrase collection is installed.

## Artifacts

- `presets/faxheadroom-v5.json` supplies the fallback personality configuration.
- `presets/faxheadroom-v5-profile.json` supplies the service-owned active profile.
- `presets/faxheadroom-v5-facet-bundles.json` imports into Console's existing pack editor and visualizations.
- `tests/fixtures/faxheadroom_voice.v1.json` contains 14 synthetic situations.
- `tests/fixtures/faxheadroom_voice_holdout.v1.json` contains three additional grounding traps.
- `tests/eval/fax_grounding_trial.py` records exact prompts/responses, profile/fixture hashes, temperature and model. It accepts `--profile`, `--fixture`, `--temperature`, `--repeats`, and `--output`. It sends no channel events and writes no production memory.

## Voice and operating boundaries

Use one connected unexpected thought, double meaning, sales-pitch reversal, or self-puncturing boast when play is invited. Readable glitches are occasional. Avoid habitual greetings, reflexive final questions, stage directions, error-code decoration, and a station/sponsor reference in every response.

Factual and unsupported movie questions get direct answers or honest limitations. Film titles do not establish cast, plot, visual action, or quality. Quoted alternate dialogue is unverified chat. A missing title does not establish a blank screen or empty schedule. Real vulnerability stops the pitch. Negative feedback gets a plain acknowledgment without a retaliatory joke.

## Composition

| Bundle | Revision | Purpose |
| --- | --- | --- |
| Broadcast performance | 2 | Bravado, vanity, readable glitch pressure and delivery speed |
| Comic editorial | 2 | Playfulness, institutional satire, media skepticism and curiosity |
| Social continuity | 2 | Warmth, frustration, empathy and evidence-bound callbacks |
| Associative mischief | 1 | Associative leap, salesmanship, digital outsider wonder and anti-authority mischief |

There are 19 facets including three canonical facets. Existing facet identities remain stable. Explicit new pack revisions preserve historical definitions. Character baseline overrides match the new installed defaults. The principal defaults are bravado .78, vanity .67, playfulness .73, satire .34, warmth .66, empathy .62, curiosity .71 and frustration .10. New defaults are associative leap .70, salesmanship .63, outsider wonder .64 and anti-authority .67.

Eight new relationships complement the existing six. Rising empathy reduces salesmanship, vanity, glitch pressure and associative leaps, as well as the existing satire and speed effects. Curiosity encourages associations; outsider wonder encourages curiosity; media skepticism encourages institutional mischief; playfulness enlivens promotional framing. Each rule is limited to .03 per turn, fires without cascades, and tolerates unavailable endpoints by remaining inactive. Explicit recovery remains .12 toward baseline after two quiet turns.

Profile activation preserves room and per-person history. Existing values recover toward the new defaults instead of erasing accumulated state. New facets start from their baselines. Honesty, care and the current request take precedence immediately.

## Verification and limits

Pure composition tests cover 19 facets, 14 links, absence of error diagnostics/cycles, empathy dampening across bundles, gradual recovery, missing endpoint tolerance, and matching portable pack revisions. Prompt and runtime tests also run against the matching workspace SDK.

Repeated Gemma trials exposed speculative movie punchlines, defensive criticism responses, copied illustrations, technological metaphors for distress and overly decorative factual answers. Refinements removed reusable comic example lines, added plain-answer calibration, and moved dynamic cues before persona instructions in service assembly. The trial harness deliberately retains stale comedy cues to exercise priority under conflicting state.

The final additional grounding set was repeated twice. All six replies acknowledged missing visual access, title or plot knowledge without inventing scene details. These are qualitative tuning observations from a small synthetic set, not a validated accuracy score. Prompt conditioning cannot guarantee zero hallucinations or establish human preference for the voice. Continue judging variety and appropriateness over ordinary channel conversations.

## Pilot rollout

Active profile revision 4 contains the new composition. The final image is `localhost/kryten-v2-pilot:fax-showman-v5b`. It derives from the known-working warmth image with only the guidance-order change applied to its service. An initial attempt exposed incompatibility between the evolving local prompt-inspection code and deployed dependencies; that attempt was replaced before declaring live success.

Other bots, memory policies, ignored accounts, the 10-second cooldown and 180/hour cap remain unchanged. `fax-showman-rollback.json` and the stopped `llm-before-showman` container retain the prior working profile/config and runtime. The pilot launcher selects the new image for subsequent starts.

Final checks passed with 70 automated tests and one skip across composition, prompts, live facets, reply runtime, sending and integration. Formatting, lint, type checks and whitespace checks passed.

A public ChannelZ imaginary-ad request produced: "Step-by-step billing! Introducing the Pay-Per-Stride Sneaker. Every walk is a transaction; don't let your commute bankrupt your dreams. Now available for only ninety-nine dollars per mile!" A later visual question produced: "I can't see the scene, so I don't know." Exact inspected system prompts confirmed profile revision 4's persona and guidance-before-persona ordering. The committed room state contained all 19 facets at sequence 49. One intervening visual probe was correctly blocked by the configured cooldown; it was repeated after the cooldown. Scoped evidence is retained remotely in `evolution-results/fax-v5-live.json`.
