# Portable TMDB lookup tools

The [plan](PLAN.md) describes the implementation. The separate
`kryten-media-mcp` project owns TMDB access; Kryten owns MCP discovery, model tool
calls, validation and final-answer generation. Each provider retains its configured
Chat Completions or Responses endpoint and sampling settings. No LM Studio-native
API or stored server conversation is used.

The [reliability plan](RELIABILITY-PLAN.md) adds application-controlled verification,
searchable full credits, TV seasons/episodes and bounded single-message answers.
The original model-directed mode remains the default for compatibility.
See [verified-mode deployment and actual chat evidence](RELIABILITY-DEPLOYMENT.md).

## Verified mode

The pilot uses the following overrides inside `media_tools`:

```json
{
  "enabled": true,
  "mode": "verified",
  "provider": "fast-fallback",
  "fallback_providers": ["local"],
  "max_calls": 4,
  "workflow_timeout_seconds": 45,
  "model_attempt_timeout_seconds": 12,
  "reply_char_limit": 224
}
```

Provider names refer to this installation's `llm_providers`: `fast-fallback` is
Gemma 26B; `local` is the qualified E4B fallback. Ordinary conversation still uses
the existing E4B-first routing. Other installations must use their own configured
names. New defaults are `mode="model"`, no provider override and no media fallback.

Verified mode first extracts a validated lookup plan using a compact dedicated
prompt. A single enclosing JSON fence is accepted because the current inference
endpoint can return fenced JSON despite `response_format`. Only known fields and
types are accepted; title/year/TV selectors are checked against supplied dialogue.
An invalid plan gets one repair attempt, then a controlled failure without a lookup.
The fresh room/memory snapshot is excluded from reference resolution; it contains
other people's dialogue. Admitted turns from this person's session can resolve
follow-ups. Missing or ambiguous titles/numbers require clarification.

Kryten executes search and relevant details/credits itself. It does not depend on
native model tool calls. Search IDs are selected by exact normalized title/original
title and supplied year; multiple equally named versions require clarification.
Episode titles can be resolved within the returned page of an identified season;
if not uniquely present, ask for the episode number rather than scanning a series.

The total verification deadline includes classification, MCP and synthesis. Each
model attempt has its own shorter deadline so a busy primary leaves time for the
qualified fallback. Ordinary requests classified as non-media retain their original
request, routing and provider timeout. The verified answer reserves space for
`(TMDB)` and gets at most one shortening/factual repair. It never dispatches a
multi-message answer or cuts through a name/fact to fit the limit. A controlled
reply asks for one fact when the model still cannot produce an acceptable draft.

Factual synthesis uses a compact dedicated policy with the bot's character name;
the full conversational persona remains on ordinary replies. This prevents its
creative-riff instructions from crowding out verified facts or being attributed
to TMDB.

External data is projected to requested fields within the evidence budget. Credit
matching examines the complete upstream set before paging, so a missing name in a
summary is not treated as proof it is absent. Omitted text/rows and match totals are
recorded. The Media lookups evidence includes classification, discovery, selection,
calls/results, model stages, attempts, projection and workflow failure reasons.

## Configuration

Install the optional `kryten-llm[tools]` dependencies and add:

```json
{
  "media_tools": {
    "enabled": true,
    "mcp_url": "http://kryten-media-mcp:8000/mcp",
    "token_env": "KRYTEN_MEDIA_MCP_TOKEN",
    "max_calls": 2,
    "max_rounds": 2,
    "timeout_seconds": 5,
    "workflow_timeout_seconds": 30,
    "result_char_budget": 6000
  }
}
```

The credential comes only from the named environment variable. Keep the MCP service
on the private network. Changing this policy requires a service restart. The
default is disabled; ordinary installations need not install the MCP SDK.

The initial pilot advertises tools only on verified, explicit mentions that look
like movie/TV questions or factual title questions. Greetings, personal-memory
questions, Observers, ambient scoring, autonomous triggers and dry runs keep their
existing path. Intent matching is deliberately small; it can miss unusual phrasing.
The model still chooses whether a lookup is needed when tools are offered.

## Original model-directed execution and bounds

Kryten discovers only `search_media` and `get_media_details`, requires read-only
annotations, and bounds the schema size. It validates model arguments against the
discovered schemas. Details IDs must have appeared in a search during the current
workflow; an invented ID cannot trigger a network lookup. Tools cannot accept a
URL, credential, arbitrary HTTP method, shell command or playback operation.

The first model call retains the normal provider timeout/retry policy. After a
tool request, at most two MCP calls/two follow-up rounds are allowed by default,
within a thirty-second workflow deadline. Each tool call has a five-second limit.
Malformed or unavailable results become data errors; repeated calls stop at the
configured limits. A missing MCP connection falls back to the configured provider
with an explicit instruction not to claim it searched TMDB.

Tool schemas/results reserve space inside the existing non-system context budget.
The temporary model request may omit older dialogue or shorten the fresh snapshot
to leave space; the ledger is not rewritten. The latest user question and trusted
persona remain present. Argument/result text is bounded and budget failures produce
a concise lookup-limit answer. External descriptions remain user/tool data, never
system instructions. The model must clarify equally named versions and cannot
infer playback or firsthand viewing from a catalogue match.

Erasure, room-generation and profile fences are checked around discovery, tool
execution, follow-up generation and final dispatch. Tool calls/results never enter
the public delivery ledger. Only the final validated answer can be dispatched;
portable history still requires its live echo before recording an assistant turn.
No tool result is automatically written as a personal fact.

## Inspection

Prompt evidence adds `media_tools`, with discovered tool names, context trimming,
validated arguments, bounded results/provenance and timings. `request_messages`
includes canonical assistant tool requests and correlated tool responses. The
provider adapter maps these to each endpoint's wire format. Completion usage sums
the model rounds. The Console's Media lookups tab shows this evidence separately,
and Ordered messages preserves tool call IDs. Credentials are excluded.

If a successful lookup informs an answer and the model omits the source name,
Kryten appends a short TMDB attribution before normal validation and formatting.

Deployment evidence, actual-model probes and rollback belong in DEPLOYMENT.md.
