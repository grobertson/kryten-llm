# Factual media tool acceptance

Deployed December 12, 2026 to the Channel-Z V2 pilot on chandra-1.local.
Ordinary requests require no TMDB or OMDb keyword. Examples:

- `FaxHeadroom who directed The Thing (1982)?`
- `FaxHeadroom who is in it?`
- `FaxHeadroom is Kurt Russell in it?`
- `FaxHeadroom what movies has Bruce Campbell been in?`
- `FaxHeadroom the Evil Dead one` (when asked which Bruce Campbell)
- `FaxHeadroom what is the IMDb rating for The Thing (1982)?`
- `FaxHeadroom who else?` (advances a paged cast list)

TMDB supplies title facts, complete available cast/crew filters, person search,
biography and filmography. OMDb adds title fallback and ratings, bound to searched
IMDb IDs. It reuses Webqueue's key via the protected media environment file; no key
is supplied to the model or library checkout adapter. OMDb's short actor list is
never treated as evidence of absence. Negative TMDB membership answers say the
person is not listed in the available credits.

Same-name people and remakes are clarified rather than selecting the first match.
Person clarification retains the original biography/filmography request. Factual
follow-ups resolve only from the requesting person's admitted dialogue, excluding
the surrounding room snapshot. Library routing clears stale selections when the
conversation changes and lets factual selections through without library choices.

Paged lists are rendered from whole verified names/titles. They include page
numbers and never claim to be exhaustive. Follow-ups advance only the same
person/title; an explicit page number is also accepted. Broad summaries have a
complete verified-sentence fallback if model drafts exceed the message budget.
Replies remain bounded to the configured public message limit.

## Validation and artifacts

Automated media/MCP tests: 79 passed, 1 skipped. Full LLM suite: 1216 passed,
30 skipped, 14 deselected; the additional cross-tool checkout regression passed
in the targeted 29-test checkout run. Changed-module Ruff and two-module typing
checks passed. Gitleaks scans passed on staged changes.

Final private acceptance used the actual warm Gemma model and real TMDB/OMDb
through an isolated MCP server: 21/21 cases passed. Coverage includes director,
writer, cast, positive/negative membership, title overview, filmography, biography,
ratings, genuine ambiguity, missing context, ordinary opinions/greetings, pronoun
follow-ups, known-for/ordinal person selection, remake-year selection and next-page
cast. Clarification is an expected result when the real API has same-name people.
No production purchase was confirmed or charged.

Runtime sources: ecosystem `72c9c69`, LLM `9d816ed`. MCP package is `0.3.0`; LLM
remains `0.14.0`. Local wheels/images were built without publishing to PyPI.
Images:

- `localhost/kryten-media-mcp:acceptance-v3-20261212`
- `localhost/kryten-v2-pilot:media-acceptance-v4-20261212`

Protected evidence, wheel hashes, build logs and original launcher/media environment:

```text
/opt/Devel/Kryten-Ecosystem/deploy/chandra-1/v2-pilot/build-media-acceptance-v3/
```

`real-model-acceptance-final.jsonl` records the private corpus and
`live-media.log` records public validation. Runtime configuration was preserved;
only the media environment gained the OMDb credential. Prior LLM/media containers
remain stopped for rollback. Disable the new instances before restoring the backed-up
launcher/environment and previous images; never run duplicate chat consumers.
The separate library adapter, payment owners, personality and memory databases
were not redeployed by this change.
