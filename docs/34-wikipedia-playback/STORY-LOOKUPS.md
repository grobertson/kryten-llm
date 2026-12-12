# Wikipedia story and classification lookups

Bug: the planner only selected Wikipedia for production/trivia and missing
financial fields. Story-setting and classification questions could fall through
to ordinary conversation or a TMDB-only synopsis. The article tool also omitted
lead, plot and thematic sections, even when Wikipedia contained the answer.

Add backward-compatible `plot` and `themes` planner fields and article topics.
Resolve the requested film/year with the existing title search before fetching
a searched Wikipedia article ID. Plot/theme fields always request article
evidence, regardless of whether TMDB supplies an overview. Keep bounded excerpts,
revision provenance, ambiguity handling, request deadlines and erasure fences.
Share excerpt space between lead and plot/analysis rather than allowing a long
lead to consume the whole response. Existing production/trivia selection remains.

Treat mixed opinion/fact questions as factual media requests. For example,
"Fax Headroom is Die Hard (1988) a Christmas movie?" must retrieve the story's
holiday setting, then distinguish that fact from interpretation of the label.
Ordinary capability questions receive accurate context about the configured
targeted Wikipedia workflow, without claiming any lookup has already succeeded.
Failed or empty excerpts mean unverified details for that request, not a blanket
claim that Wikipedia access is absent.

Validation covers non-holiday setting questions, explicit Wikipedia requests,
TMDB synopses that omit the holiday, unknown/failed article results, searched
IDs and revision provenance, and long leads that would hide plot evidence.

The private model test also exposed an existing short-answer weakness: the
rewrite attempt did not receive the rejected draft. Answer requirements now
appear beside the evidence, and the one permitted rewrite receives its draft
and a direct instruction to keep only the answer and verified basis. This keeps
the existing 224-character public limit, including source attribution.

## Validation and rollout status

Validated and deployed December 12, 2026 after explicit rollout approval.

- Final full LLM and media MCP suite: 1292 passed, 31 skipped, 14 deselected.
- Focused verified-media/Wikipedia suite: 64 passed.
- Changed-source Ruff and Git whitespace checks passed.
- Mypy reported the existing WikipediaClient.search override mismatch inherited
  from TMDBClient.search; this signature is unchanged by the patch.
- Private configured-model/real-API acceptance: 8/8 passed. Three differently
  worded Christmas-movie requests all used search_media, get_media_details,
  search_wikipedia and get_wikipedia_article, and answered with Christmas-setting
  evidence within the public limit. Party setting, location, explicit Wikipedia,
  capability awareness and the existing director path also passed.

Candidate images:

```text
localhost/kryten-story-media:20261212-v2
  edff3b8f89803d3f410ee4744305ab36707059ceda167b62addfea7b3e9ffb07
localhost/kryten-story-llm:20261212-v2
  d85658ce42dd39739fe30b2bf43878ed062410756da94148a3cc79eaae73b3b1
```

Protected evidence on the existing pilot host:

```text
/opt/Devel/Kryten-Ecosystem/deploy/chandra-1/v2-pilot/build-wiki-story-v2/
```

The initial test run and rejected drafts remain in build-wiki-story-v1.
Temporary acceptance containers are stopped. The live pilot uses the two tested
images above. Its original containers are retained stopped as
kryten-v2-pilot-media-before-story-v2 and kryten-v2-pilot-llm-before-story-v2.
The previous launcher and runtime-settings hashes are retained in before/.
The deployment script only called start_media/start_llm, never the pilot seed
workflow. It verified candidate image IDs, unchanged settings hashes, all ten
pilot containers and authenticated gateway readiness. A final check from the
running LLM container successfully discovered both Wikipedia tools and fetched
Die Hard's Christmas plot evidence with article revision provenance. Rollout
metadata is retained in deployed.json. No chat test messages were sent, and no
runtime settings or credentials were changed.
