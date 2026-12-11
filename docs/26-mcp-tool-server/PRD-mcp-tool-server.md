# PRD: MCP Tool Server (Operator Surface)

**Sprint**: 26 — `26-mcp-tool-server`
**Status**: Planned — discovery only; no sorties committed
**Gate**: None. Independent of Sprints 24/25 (seed work). Safe to start in parallel.
**Builds on**: Sprint 8 (vector store), Sprint 10 (memory privacy & rank gating), Sprint 12 (eval harness)
**Workflow**: [../../../AGENT-WORKFLOW-GUIDE.md](../../../AGENT-WORKFLOW-GUIDE.md)
**Open questions**: Answered 2026-10-01 (see §1.2). Deferred items in §12.

---

## 1. Executive Summary

### 1.1 What this is

An **MCP tool server** exposing the Kryten ecosystem to LLM-based operator tooling.
Consumers are **our own automation** — principally the two running `kryten-llm` instances
(`faxybrown-llm`, `vhsoracle-llm`) — not end users of the channel.

### 1.2 Scope decisions (answers to the three framing questions, 2026-10-01)

| Question | Answer | Consequence for this PRD |
|---|---|---|
| Who are the MCP clients? | **Our own tooling, principally the two kryten-llm instances.** | **Inverts the original premise.** Not a user-facing surface → no device-key auth, no per-user identity, no rank plumbing. Operator-grade only. Dramatically smaller build. |
| Memory transparency in scope given culture? | **No.** | `inspect.user` / `memory.search` are operator tools only. No "what does the bot know about me" UX. Removes the largest privacy-surface concern from the original proposal. |
| Is the api-gate placeholder key a blocker? | **No** — api-gate is containerized and not externally reachable. | api-gate is **not a dependency** of this PRD. The MCP server talks NATS directly. The key-rotation item stays an ops note, not a prerequisite. |

**The net effect of these answers is that this is a much smaller, lower-risk project than
originally scoped.** Roughly 80% of the original proposal's complexity (auth, identity,
impersonation, per-user authorization, webqueue device keys) is eliminated up front.

### 1.3 The one genuinely new capability

Everything below is *already built* and reachable over NATS today. The only thing that does
not exist anywhere in the ecosystem is **tool-calling support in kryten-llm itself** —
verified exhaustively, see §4.2. That gap is what makes this a sprint rather than a config
change, and it is why §5 spends its effort on `LLMRequest`/`LLMManager` rather than on the
tool catalog.

---

## 2. Problem Statement

The Kryten ecosystem exposes a large, genuinely useful programmatic surface — 15 commands on
`kryten.llm.command`, 27 on `kryten.userstats.command`, 38 on `kryten.economy.command` —
and **none of it is reachable from an LLM**. There is no MCP server anywhere in the
constellation. Meanwhile kryten-llm itself cannot consume tools at all (§4.2), so even a
running MCP server would have nothing to connect to it.

Operators therefore cannot ask questions like:

- *"What does the store actually know about user X?"* — only answerable via `psql` or the
  unauthenticated CLI, neither of which is available on the container host.
- *"Did my ranking change regress recall?"* — `run_eval_suite()` exists but needs a source
  checkout and a terminal.
- *"Why did the bot say that?"* — `context.get` returns the full prompt chain over NATS,
  but correlating a chat message to its `correlation_id` is manual.

### 2.1 Non-goals

- **Not a user-facing feature.** No browser, no channel members, no self-service. Explicit.
- **Not api-gate's job.** api-gate remains the HTTP→NATS edge for the web client. This is a
  second, operator-only edge. (See §7 for why not a route inside api-gate.)
- **Not an agent.** Tool-calling is the *means*; there is no agent loop, no planning, no
  autonomous behaviour. See REQ-26-6 for the deliberate cap.
- **Not a Chat-MCP-server replacement.** We are not exposing kryten-llm *as* an MCP server.
  We are building a separate tool server that kryten-llm can *call into*.

---

## 3. Goals and Success Metrics

| Metric | Target |
|--------|--------|
| `kryten-mcp` boots, lists tools over MCP stdio/HTTP | Pass |
| Tool catalog size is 10–15 curated tools, not a 1:1 command dump | Pass |
| Every tool maps to an existing, already-tested NATS command | 100% |
| kryten-llm can execute a tool call and incorporate the result | Pass |
| Tool-call failures degrade gracefully (never crash the chat turn) | Pass |
| No change to the chat-trigger path when tool-calling is disabled | Pass — default off |
| Tool execution is observable on `/metrics` | Pass |
| Zero new NATS subjects; zero new KV buckets; no new state ownership | Pass |

---

## 4. Current State (verified 2026-10-01)

### 4.1 What already exists

| Capability | Location | Status |
|---|---|---|
| 15 LLM commands | `kryten_llm/components/command_handler.py:252-269` | ✅ working |
| `forget.user` / `inspect.user` with rank gating | `command_handler.py:602-692` | ✅ working, audited |
| Memory rank gate model | `_caller_rank()` / `_caller_username()` reading `meta.rank` / `meta.username` | ✅ working |
| Semantic recall (user + query + top_k + min_similarity) | `__main__.py:1128-1207` (`cmd_memory_recall`) | ✅ CLI-only |
| Eval suite (recall@5, contradiction, disclosure) | `eval_runner.py` (`run_eval_suite`) | ✅ CLI-only, no NATS needed |
| Now-playing / room state | robot-owned KV `kryten_{channel}_*` | ✅ readable |
| Moderation gate | `moderation_gate.py` — `entry.list` on `kryten.moderator.command` | ✅ working, but `self._mod_gate` is `None` unless `cross_user.enabled` |

### 4.2 What does not exist: tool-calling in kryten-llm

Verified by exhaustive search of `kryten_llm/**`:

| Identifier | Hits |
|---|---|
| `tool_call` / `tool_calls` / `function_call` / `tool_choice` / `finish_reason` | **0** |
| `tools` (any form) | **0** |
| `agent` | **0** |
| `assistant` | **0** |

**`LLMRequest` (`models/phase3.py:39-59`) has 7 fields** — `system_prompt`, `user_prompt`,
`temperature`, `max_tokens`, `preferred_provider`, `response_format`, `provider_list`.
There is **no `tools`, no `tool_choice`, and no `messages` field.** The contract is
structurally hard-coded to exactly two strings.

**The provider payload (`llm_manager.py:499-508`) has 4 fixed keys + 1 conditional:**

```python
payload = {
    "model": provider.model,
    "messages": [
        {"role": "system", "content": request.system_prompt},
        {"role": "user",   "content": request.user_prompt},
    ],
    "temperature": temperature,
    "max_tokens": max_tokens,
}
if request.response_format is not None:
    payload["response_format"] = request.response_format
```

`"messages":` occurs **exactly once** in the entire package. There is no `.append()`, no
loop, no third turn. All **7** `LLMRequest` construction sites pass exactly two strings
(`llm_manager.py:272`, `command_handler.py:162`, `llm_extractor.py:215/233`,
`service.py:490/844/909`).

**Response parsing (`llm_manager.py:561-577`) reads only text.** It unconditionally subscripts
`data["choices"][0]["message"]["content"]`. A tool-call response (`content: null` +
`tool_calls`) would therefore either **silently drop** the tool calls or produce
`LLMResponse(content=None)` — a `None` that violates `content: str` and blows up much later
at `service.py:511` (`format_response(response.content)`), far from the cause.

### 4.3 Implications

The gap is **total but shallow**. There is no code to un-comment; it is greenfield. But the
seams are few and obvious:

1. `LLMRequest` needs `tools` + `tool_choice` → 2 new optional fields, no migration
   concerns (all 7 call sites use keyword args).
2. `llm_manager.py:499-508` is the **single** payload construction site → one
   `if request.tools:` block mirroring the existing `response_format` pattern.
3. `llm_manager.py:561-577` is the **single** parse site → needs a `content or ""` guard plus
   a new `LLMResponse.tool_calls` field to avoid the `None` crash.
4. **The hard part is #4:** an agentic loop needs a *conversation*, and `LLMRequest` cannot
   express one. The `system_prompt`/`user_prompt` pair is load-bearing across all 7 call
   sites including the Jinja template builders. Replacing it with a `messages` list is the
   bulk of the effort and **the main architectural risk of this sprint**.

---

## 5. Technical Architecture

### 5.1 Component shape

```
┌──────────────────────────────────────────────────────────┐
│  Operator / CI / future in-bot tooling                    │
└────────────────────────┬─────────────────────────────────┘
                         │ MCP (stdio or HTTP)
┌────────────────────────▼─────────────────────────────────┐
│  kryten-mcp  (NEW service — edge, no state, no KV)        │
│   • curated tool catalog (10–15)                          │
│   • MCP ↔ NATS translation                                │
│   • NO auth (see §7.2)                                   │
└──────┬─────────────┬──────────────┬──────────────┬────────┘
       │             │              │              │
       ▼             ▼              ▼              ▼
  kryten.llm.    kryten.userstats. kryten.economy. kryten.robot.
  command        command            command        command
  (15 cmds)      (27 cmds)          (38 cmds)      (state)
```

### 5.2 Why kryten-llm gains tool-calling

This is the piece that makes the sprint more than a proxy. Once `LLMRequest` carries
`tools`, kryten-llm's own bots can call ecosystem tools — e.g. the bot could look up a
user's stats or check moderation status before responding. **This is deliberately NOT a
goal of Sprint 26** (see REQ-26-6); Sprint 26 builds and validates the *capability*. Whether
to *use* it in the chat path is a separate, later decision that should be made with real
tool-call telemetry.

### 5.3 Tool catalog (curated — NOT a 1:1 command dump)

Counting 15 + 27 + 38 = **80 commands**. An LLM handed 80 tools selects poorly; this is the
most common way MCP servers fail in practice. The catalog is therefore **capped at 10–15**
with a discovery tool for the rest.

| Tool | Backing command | Notes |
|---|---|---|
| `memory_search` | *(new — see REQ-26-8)* | user + query + top_k + min_similarity, semantic |
| `memory_forget_user` | `forget.user` | **destructive**; rank-gated upstream |
| `memory_inspect_user` | `inspect.user` | rank-gated upstream |
| `llm_context_recent` | `context.recent` | limit ≤ 50 |
| `llm_context_get` | `context.get` | full prompt chain by `correlation_id` — the replay debugger |
| `llm_personality_get` | `personality.get` | read-only |
| `llm_providers_list` | `providers.list` | keys masked upstream |
| `llm_health` | `system.health` | |
| `user_profile` | `userstats user.profile` | the WebUI-shaped alias |
| `user_stats_global` | `userstats stats.global` | top users, watermarks, population |
| `channel_all_stats` | `userstats channel.all_stats` | the `gather` mega-query |
| `economy_account_summary` | `economy account.summary` | balance + rank + perks + vanity |
| `economy_leaderboard` | `economy leaderboard` | |
| `now_playing` | robot KV / `state` | |
| `list_commands` | *(discovery)* | searches the 80-command catalog by keyword |

**Explicitly excluded** (with reasons — this is the governance content of the PRD):

| Excluded | Reason |
|---|---|
| `TriggerEngine.check_triggers` | **Stateful** — advances `messages_since_last_trigger` and rolls dice. Would perturb live bot behavior. |
| `SpamDetector.check_spam` | **Stateful** — applies real penalties. |
| `RateLimiter.check_rate_limit` | **Stateful** — only safe via read-only `_get_rate_limit_snapshot()`. |
| `store.reset()` / `memory reset` | Total destruction of all memory. |
| `system.shutdown` / `system.reload` | Destructive ops control; out of an LLM's reach by design. |
| `personality.update`, `triggers.update`, `rate_limits.update` | Live config mutation — an LLM should not silently retune a persona mid-channel. |
| Anything with `anthropic` provider type | **Declared in config but not implemented** — `_call_provider` raises `ValueError` for it (`llm_manager.py:462`). Would fail confusingly. |
| `timeseries.kudos` | Documented stub returning `{"data": []}` (`nats_publisher.py:525`). |
| `channel.all_stats` at full breadth | Included, but **limit-capped** (`limits` param) to bound response size. |

### 5.4 MCP tool annotations

Map the existing authz tiers onto MCP's honesty signals:

| Annotation | Tools |
|---|---|
| `readOnlyHint: true` | all read tools, `llm_health`, `list_commands` |
| `destructiveHint: true` | `memory_forget_user` |
| `idempotentHint: true` | `memory_search`, `memory_inspect_user` (read-only reads) |

`memory_forget_user` **must** be annotated destructive and **must** be the only tool that can
mutate memory. Upstream rank enforcement is unchanged and still applies.

---

## 6. Requirements

Numbering: `REQ-26-N`.

### Sortie 1 — kryten-llm tool-calling capability

| ID | Requirement |
|---|---|
| REQ-26-1 | `LLMRequest` gains `tools: Optional[list[dict]] = None` and `tool_choice: Optional[str] = None`. Defaults preserve current behavior exactly. |
| REQ-26-2 | `llm_manager.py` includes `tools`/`tool_choice` in the provider payload **only** when non-empty — mirroring the existing `response_format` conditional. Zero behavior change when unset. |
| REQ-26-3 | `LLMResponse` gains `tool_calls: Optional[list[dict]] = None`. |
| REQ-26-4 | Response parsing guards `content or ""` so a tool-call-only response (`content: null`) **cannot** produce `LLMResponse(content=None)`. Prevents the latent `None` crash at `service.py:511`. |
| REQ-26-5 | Tool-call payloads that kryten-llm receives are **logged and ignored**, not executed, unless a follow-up sprint enables execution. Rationale: shipping a capability without a consumer risks silent misbehaviour. |
| REQ-26-6 | **No agent loop.** No planning, no autonomous tool execution, no recursive calls. Tool-calling is a transport capability only. |
| REQ-26-7 | `LLMRequest.messages: Optional[list[dict]]` to support multi-turn (tool result) conversations. **Additive and optional** — the existing `system_prompt`/`user_prompt` pair must continue to work for all 7 call sites. This is the main design risk (§7.3). |

### Sortie 2 — memory.search NATS command

| ID | Requirement |
|---|---|
| REQ-26-8 | New `memory.search` command on `kryten.llm.command`. Params: `username` (required), `query` (required), `top_k` (default 10, max 50), `min_similarity` (optional). |
| REQ-26-9 | **Authorization mirrors `inspect.user`**: self (`meta.username == target`) always allowed; otherwise `meta.rank >= memory_commands.forget_min_rank`. Denials logged in the existing `audit: ...` format. |
| REQ-26-10 | Uses the **injected provider** (`provider._store`, `provider._embedder`), NOT a rebuild via `build_embedder`/`build_vector_store`. Same pattern `_handle_inspect_user` already uses for `provider._store` (`command_handler.py:747`). |
| REQ-26-11 | `min_similarity` default read from **`provider_cfg["retrieval"]["min_similarity"]`** — see §9.1 for the bug this avoids. |
| REQ-26-12 | Return `{username, query, total_for_user, returned, results: [{id, document, category, importance, confidence, similarity, created_at}]}`. `similarity = 1.0 - distance`, clamped to `[0, 1]`. |
| REQ-26-13 | **Single-channel caveat documented**: `domain`/`channel` derive from `config.channels[0]` (`long_term_memory.py:352-356`), and `service.py:283-292` `break`s on the *first* LTM provider. Multi-channel deployments reach only the first. |
| REQ-26-14 | Returns `"memory provider not available"` when the provider is absent — exact precedent from `_handle_forget_user`. |

### Sortie 3 — kryten-mcp service

| ID | Requirement |
|---|---|
| REQ-26-15 | New service `kryten-mcp` using `KrytenClient` (never raw `nats-py`). Subscribes/requests only; **owns no KV bucket**, publishes no events. |
| REQ-26-16 | Curated catalog of 10–15 tools (§5.3) + `list_commands` discovery tool. |
| REQ-26-17 | Each tool declares an `inputSchema` and returns structured content. MCP↔NATS envelope translation in one place. |
| REQ-26-18 | `memory_forget_user` annotated `destructiveHint: true`; all other tools `readOnlyHint: true`. |
| REQ-26-19 | Handle upstream `success: false` and NATS timeouts as **tool errors with clear messages**, never as silent empty results. |
| REQ-26-20 | Health endpoint + lifecycle heartbeat via `KrytenClient` service metadata. |
| REQ-26-21 | Config: JSON, auto-discovery (`--config` → `/etc/kryten/kryten-mcp/config.json` → `./config.json`). `config.example.json` shipped. No hardcoded subjects. |

### Sortie 4 — observability & CI

| ID | Requirement |
|---|---|
| REQ-26-22 | Expose `kryten_mcp_tool_calls_total{tool,status}` and `kryten_mcp_tool_errors_total{tool,reason}` on `/metrics`. |
| REQ-26-23 | Expose `kryten_llm_tool_call_responses_total{provider}` in kryten-llm's metrics (requires REQ-26-3). |
| REQ-26-24 | **Fix the `eval_runner` packaging defect** before exposing it as a tool (§9.2), or explicitly defer it. |
| REQ-26-25 | Document the CI use case: `memory eval` as a regression gate on retrieval changes. |

---

## 7. Architectural Decisions & Trade-offs

### 7.1 Why a separate service, not an api-gate route

| Option | Verdict |
|---|---|
| **New `kryten-mcp` service** | ✅ **Chosen.** It's an *edge* (same category as api-gate), so not a layering violation. Owns no state. Doesn't turn api-gate into a monolith. Avoids NATS→HTTP→NATS round-tripping. Can be deployed/restarted without touching the web client path. |
| Route inside api-gate | ❌ api-gate's auth is a flat god-key list with **no identity binding** — a bad foundation for LLM-driven calls. Avoids turning api-gate into a monolith. |
| Colocate with kryten-llm | ❌ Couples the bot's lifecycle to tooling availability. A tool-server crash must never take down chat. |

### 7.2 Why no auth on kryten-mcp (operator-only)

Per the §1.2 decision, consumers are our own tooling. api-gate is containerized and not
externally reachable, and kryten-mcp is likewise internal-only.

**This is a deliberate risk acceptance, not an oversight.** It is safe *only* because:

1. kryten-mcp binds to **loopback / internal network only** — MUST NOT bind `0.0.0.0`.
2. No tool that mutates state is exposed except `memory_forget_user`, which is rank-gated
   **upstream in kryten-llm** — the MCP layer adds no authority of its own.

⚠️ **If kryten-mcp is ever exposed beyond the internal network, this decision must be
revisited before deployment.** Add `Require-HumanApproval` on the destructive tool at minimum.

### 7.3 Why the `messages` refactor is the main risk (REQ-26-7)

An agentic loop requires appending an `assistant` tool-call turn and a `tool` result turn.
`LLMRequest` cannot express either. Two options:

| Option | Risk |
|---|---|
| **Add optional `messages`, keep `system_prompt`/`user_prompt`** | ✅ Chosen. Additive; all 7 existing call sites untouched. Slight redundancy in the model. |
| Replace with `messages` only | ❌ Breaks 7 call sites including both Jinja `prompt_builder` paths. High regression risk for zero benefit in Sprint 26. |

Precedence rule: when `messages` is set, it wins; `system_prompt`/`user_prompt` remain for
the legacy path. This keeps REQ-26-7 forward-compatible without a migration.

---

## 8. Risks

| Risk | Severity | Mitigation |
|---|---|---|
| `messages` refactor regresses the chat path | **High** | Additive-only (REQ-26-7); 946 existing tests as regression net; default-off |
| `content: null` crash once providers emit tool calls | Medium | REQ-26-4 guard, **before** any tool is enabled |
| 80 tools degrades LLM tool selection | Medium | Cap catalog at 10–15 + `list_commands` (§5.3) |
| `memory_forget_user` wipes a live store by mistake | **High** | Destructive annotation + upstream rank gate + human approval |
| kryten-mcp bound on `0.0.0.0` becomes an unauthenticated wipe vector | **High** | Loopback-only; §7.2 is a hard requirement, not a default |
| Single-channel assumption breaks | Low | REQ-26-13 documents it; `break` on first provider is pre-existing |
| MCP SDK choice locks the ecosystem in | Low | SDK is internal to kryten-mcp; NATS is the real contract |

---

## 9. Known Defects Found During Discovery

These are **pre-existing** and surfaced while grounding this PRD. Listing rather than fixing,
since they're out of scope.

### 9.1 CLI `memory recall` ignores configured `min_similarity`

`__main__.py:1128-1207` reads `provider_cfg.get("min_similarity", 0.25)` from the **top level**
of the provider config. But `LongTermMemoryProvider.from_config` reads it from a **nested
`retrieval` block** (`long_term_memory.py:390`, from `retrieval_cfg = pcfg.get("retrieval", {})`
at `long_term_memory.py:347`).

The CLI's `0.25` default is correct only **by coincidence**. If an operator sets
`retrieval.min_similarity` in `config.json`, the CLI silently ignores it.

**→ REQ-26-11** requires reading the nested path. The CLI itself remains unfixed (out of scope).

### 9.2 `eval_runner` breaks in a wheel install

`run_eval_suite()` does an **absolute** `from tests.eval.harness import ...`, and
`_DEFAULT_FIXTURE_DIR` resolves `../tests/eval/fixtures`. `tests/` is very likely not shipped
in the wheel, so `ModuleNotFoundError` in an installed service.

**→ REQ-26-24**: fix (make harness paths package-relative, or ship fixtures as package data)
or explicitly defer the eval tool.

### 9.3 `LongTermMemoryProvider.stats()` under-delivers

Returns only `{"total_facts": N}` despite a docstring promising per-user and per-category
counts. Don't expose it as a tool until fixed.

### 9.4 `userstats timeseries.kudos` is a stub

Returns `{"data": []}` (TODO at `nats_publisher.py:525`). Exclude from the catalog.

### 9.5 Self-service inspect broadcasts to public chat

`service.py:1324-1348` replies with fact summaries via a **public chat message**, not a DM,
so summaries are visible to the whole channel. Currently gated by `self_service.enabled`
(default `false`; live `config.json` sets it `true`).

**Out of scope for Sprint 26** (operator-only, no self-service). **But it should be fixed
before any self-service UX is ever built**, and it's a good argument for the §1.2 decision.

### 9.6 Provider error envelopes are double-wrapped

`_handle_command` wraps handler results in `{service, command, success, data}`. But
`forget.user`/`inspect.user` return **full envelopes** from inside the handler on error paths,
so a failure gets nested under `data` while still reporting `success: True`
(`command_handler.py:279-285` vs `630-692`).

**→ REQ-26-19** requires kryten-mcp to handle upstream `success: false` explicitly rather than
trusting the outer wrapper.

---

## 10. Deployment

| Concern | Decision |
|---|---|
| Transport | MCP **stdio** for CI/local; HTTP optional. NATS is the real contract either way. |
| Binding | Loopback / internal only (§7.2) |
| systemd | `systemd/kryten-mcp.service`, `User=kryten`, `Restart=on-failure`, `After=nats.service` |
| Config | `/etc/kryten/kryten-mcp/config.json`, JSON, auto-discovery |
| Publishing | `publish.sh` / `publish.ps1` (`uv build` + twine) |
| Observability | `/health`, `/metrics` on a non-conflicting port (llm=28286, userstats=28282, moderator=28284, economy=30290 — **pick 28287** unless a future economy metrics port claims it) |
| Version | `pyproject.toml [project] version` only |

---

## 11. Validation Plan

Per AGENT-WORKFLOW-GUIDE, every sortie ends with the full gate:

```
uv run black .
uv run ruff check --fix .
uv run mypy <module>
uv run pytest
```

Additional per-sortie:

| Sortie | Validation |
|---|---|
| 1 | Unit tests: payload contains `tools` only when set; `content or ""` guard fires on `content: null`; `messages` precedence over legacy pair; **existing 946 tests unchanged** |
| 2 | `memory.search` authz matrix (self / rank 0 / rank 2); empty result; similarity clamping; provider-absent path |
| 3 | Tool-schema snapshot test; upstream-failure translation; loopback binding assertion |
| 4 | `/metrics` series present; CI run of `memory eval` green |

---

## 12. Open Questions & Deferred Items

**All three framing questions are answered** (§1.2). Remaining items:

| # | Question / Item | Status |
|---|---|---|
| 1 | **MCP SDK choice** (official `mcp` Python SDK vs. minimal custom stdio implementation). Leaning official-SDK; it is confined to kryten-mcp so the blast radius is small. | Open — Sortie 3 |
| 2 | **Should kryten-llm's bots actually *use* tools in chat?** Sprint 26 builds the capability only (REQ-26-5 ignores received tool calls). Enabling in the chat path needs its own sprint, driven by telemetry. | **Deferred — deliberately** |
| 3 | `eval_runner` wheel-install fix (§9.2) — fix now or defer the eval tool? | Open — REQ-26-24 |
| 4 | `LongTermMemoryProvider.stats()` under-delivery (§9.3) — fix before exposing. | Deferred |
| 5 | api-gate placeholder bearer key — user judges this low-risk (containerized, not externally reachable). Retained as an ops note only; **not** a prerequisite for this sprint. | Accepted |
| 6 | Does Sprint 24/25 (reverse-seed, parallel-seed) land first? Independent — but confirm no `memory` config key collisions if `memory.search` adds any. | Verify before Sortie 2 |

---

## 13. Recommendation

**Proceed with Sorties 1–3 as scoped.** The tool catalog (Sortie 3) is the smallest,
lowest-risk win and delivers value on its own. Sortie 1 (kryten-llm tool-calling) is the
larger, riskier piece — the `messages` refactor deserves its own careful review before code.

**Start with Sortie 3 + Sortie 2 in parallel**: they have no dependency on each other, and
together they make the ecosystem's 80 commands usable by tooling — the concrete, immediate
win — while Sortie 1 is scoped, reviewed, and built behind a default-off flag.