# Grounded fact extraction

The historical audit found that a blanket second pass removed too many useful
facts. This sortie moves quote selection earlier, uses focused verification,
and measures recall with identical eligible messages.

## Requirements

- Preserve the legacy heuristic and LLM paths for existing deployments. An
  opted-in extractor supplies a source ID and exact span for every claim that
  it admits.
- Distinguish eligible messages from context and capture the playing title at
  intake. Keep actual speaker and message identity independent of model output.
- Verify risky claims and offer one citation repair across eligible messages.
  Keep uncertain claims and bounded supporting rows available to an operator.
  Exclude pending claims from recall, observe retention, and clear them when
  the associated person is forgotten.
- Compare baseline, grounded focus-only, and grounded with context on a fresh
  sample. Keep the eligible rows and judging rubric identical. Support blinded
  human labels and report their coverage separately from model judgments.
- Verify realistic synthetic fixtures before attempting a read-only historical
  evaluation. Existing service deployments and stores are outside the rollout.

## Configure an extractor

Set the long-term memory provider's extractor type to llm and enable
extractor.grounded.enabled. context_messages extends the attribution window.
Each batch discovers from its eligible rows first. For empty or ambiguous
discoveries, the extractor can supplement them using separately identified
context rows. Context also informs targeted citation repair and verification.
Set heuristic_pregate to false to make all safe messages eligible at intake.
The primary model is still configured under extractor.llm. Supply a separate
provider map and priority under extractor.grounded.verifier to use another
model for repair and review. Both use the same provider config shape.

The inbox defaults to a bot-specific SQLite file under the service's data
directory. For a service and a local operator that use different working
directories, set a shared absolute extractor.grounded.review_path. Keep this
path private and unique per bot. Drafts expire after 14 days by default and are
pruned on inbox access. Each user can have 100 pending drafts. User forget removes their drafts and fences pending
writes that began before the forget.

## Recover missed facts into the inbox

Set `extractor.grounded.recover_empty_to_review` to true for a grounded
provider with its review inbox enabled. A usable grounded pass with zero
proposals can try the baseline extractor, then check those candidates with
the configured verifier. Each accepted draft includes its evidence source
and a suggested exact quote. Operator approval is required before recall.
Dry-run extraction skips recovery.

## Review unresolved facts

Use the bot's service configuration for the following commands. Listing shows
the draft ID and the eligible source rows. An approval can edit the claim and
must cite an exact quote from one of those rows.

    uv run kryten-llm --config BOT_CONFIG memory review --user USER
    uv run kryten-llm --config BOT_CONFIG memory review --approve ID --message-id MESSAGE_ID --quote "Exact span" --summary "Reviewed claim"
    uv run kryten-llm --config BOT_CONFIG memory review --dismiss ID

## Compare extraction and context

The audit runs the current extractor, the evidence-first extractor on the
eligible messages alone, and the evidence-first extractor with surrounding
context. Use --playing-titles with a JSON map from sampled window number to
verified titles if the archive has synchronized media metadata. The reference
reader and blind grader see the same eligible rows across arms. The default
sample excludes both earlier Chandra audits.

    uv run python -m tests.eval.grounded_audit --ssh-host USER@HOST --log LOG_PATH --windows 48

To collect independent labels, repeat the same sample command with
--label-packet PRIVATE_PATH. The packet defaults to 12 blinded windows and
includes the rubric and eligibility markers. Human reviewers fill each facts
list. An empty list marks a reviewed window with no facts. A null list leaves
a window unreviewed. Repeat the audit with --human-labels PRIVATE_PATH to score
coverage against those labels separately. Model judgments still assess
candidate precision and match equivalent wording. The packet contains
pseudonymized chat text, so keep it outside the repository.

## Historical follow-up

The 16-window Chandra rerun used seed 6074173 and six context rows on either
side of eight fixed eligible messages. The independent model reviewer
produced complete grades for 15 windows and 18 reference facts. The source
log supplied chat text without synchronized playing titles.

| Policy | Suitable claims | Reference facts recovered |
| --- | ---: | ---: |
| Current extractor | 38/65 | 2/18 |
| Evidence-first, eligible rows only | 13/21 | 1/18 |
| Evidence-first with supplementary context | 17/28 | 2/18 |

The context pass matched the baseline's reference coverage while submitting
fewer candidates. The uncertainty intervals were wide. Reference coverage was
low across all arms, so this sample supports further validation with an
independent human reference set. An earlier 48-window calibration had only
12 fully graded windows after local reviewer failures.

With a verified title in the synthetic LM test, the extractor recovered the
named movie, exact watch count, time qualifier, and separate preference.
Without the title, it kept the two ambiguous drafts in review.

## Diagnose misses with human labels

Freeze 12 representative windows and three windows for each challenge
family of quotations, relatives, negation, and unresolved references.
The challenge windows use lexical cues. They describe the shape of the
sample and carry no verdict about any conversation. Keep estimates for
ordinary traffic separate from the challenge cases.

    uv run python -m tests.eval.fact_diagnostic sample --ssh-host USER@HOST --log LOG_PATH PRIVATE_DIRECTORY
    uv run python -m tests.eval.fact_diagnostic trace PRIVATE_DIRECTORY

Sampling excludes ZcoinBank and VHSOracle before pseudonymizing authors.
It also drops standalone heist joins and race commands and preserves
ordinary sentences that use the word join. The archive is read in place.
The packet and the extraction trace contain pseudonymized material and
belong in the operator's private directory. The live observer and both
seed modes apply the shared game-command filter. The bot names for live
and seed intake come from write.observe_exclude_users in the memory
provider configuration. Live and seed fact prompts also omit standalone
quoted dialogue, including quotes with chat reactions or stage directions.
A sentence with unquoted content, such as a personal statement containing
a quoted movie title, stays eligible. LLM seed filtering happens after
batch construction so existing checkpoint offsets still refer to the same
archive rows.

Open annotate.html from the private directory in a browser. Record
facts from the highlighted rows and mark windows reviewed, including
windows with zero facts. Download progress as a JSON file and open that
file through the page to resume. The first packet contains the chat
sample alone. The trace replays both extraction policies offline and
checkpoints each completed window so a retry can resume from disk.

After freezing the labels, generate a second packet. Its candidate
verdicts and semantic match links remain independent of model scoring.
Alternatives use commas, and claims that establish a reference jointly
use a plus sign. For instance, C01+C03,C07 gives one joint match and
one alternative single match. Pipeline stages stay hidden until the
report step.

    uv run python -m tests.eval.fact_diagnostic reconcile PRIVATE_DIRECTORY --labels LABELS_JSON --out RECONCILE_HTML
    uv run python -m tests.eval.fact_diagnostic report PRIVATE_DIRECTORY --labels LABELS_JSON --verdicts VERDICTS_JSON --out REPORT_JSON

The report identifies the furthest stage reached by each reference,
the workload from pending drafts, and useful candidates missing from
the reference list. It reports unavailable model windows separately.
A candidate marked retained has passed extraction and fact admission
checks used in the audit. The trace does not exercise vector deduplication
or persist facts to a bot store.

Once a change addresses a measured loss, use a fresh sample for validation.
--fresh-holdout excludes the earlier audits and the diagnostic windows
using the same author and game-command filters.

    uv run python -m tests.eval.grounded_audit --ssh-host USER@HOST --log LOG_PATH --windows 96 --fresh-holdout

### Compare the quoted-dialogue filter

Keep the original annotation packet and labels. Replay the quote filter
on the same windows using the following command. It runs the model again
only for windows where at least one input row changes.

    uv run python -m tests.eval.fact_diagnostic trace PRIVATE_DIRECTORY --quote-filter

Add --quote-filter to both reconcile and report for a three-arm comparison.
The report can identify a human-labeled fact whose source was removed by
the filter. The original trace and first-pass label fingerprints remain
available for the paired review.

### Validate recovery on a fresh sample

The recovery audit freezes 16 natural windows outside the earlier audit
and diagnostic samples. It checks the same quote and game filters used by
fact intake. Recovery runs only when grounded discovery returns usable
output with zero proposals. Huihui supplies fallback candidates. Eligible
candidates need a same-speaker citation before Gemma checks the claim and
returns exact supporting evidence. The audit exercises this path offline.

    uv run python -m tests.eval.recovery_audit collect PRIVATE_DIRECTORY --ssh-host USER@HOST --log LOG_PATH
    uv run python -m tests.eval.recovery_audit score PRIVATE_DIRECTORY VERDICTS_JSON

Open review.html in the private directory. It shows a fixed random sample
of up to 14 admitted and 6 withheld claims without revealing which decision
the pipeline made. Reviewers give a verdict for each claim. References and
match links are unnecessary for this round. The resulting counts describe
how well the recovery check screens same-speaker proposals. A separate
reference set would be needed to estimate recall across all chat traffic.
