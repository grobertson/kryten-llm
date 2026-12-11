# Shared TMDB MCP tools and portable bot tool use

Requested 2026-12-01. Build a reusable read-only TMDB MCP service and let Kryten
execute model-requested lookups through its existing provider endpoints. Reuse the
TMDB credential already deployed for webqueue without changing or restarting it.

Status: implemented and deployed. See [deployment evidence and rollback](DEPLOYMENT.md).

## Tools and behavior

- `search_media(query, media_type?, year?)`: bounded movie/TV candidates with title,
  year, media type, TMDB ID, short overview and source URL. Keep ambiguous matches
  explicit; do not automatically treat the first result as the correct title.
- `get_media_details(media_type, tmdb_id)`: bounded metadata, synopsis, runtime,
  genres and relevant credits, with retrieval time and source provenance.
- Prefer lookup for concrete factual title questions; don't rely on the model
  admitting ignorance. Ask for year/type clarification when needed. A TMDB match
  never establishes what is currently playing or that the bot has watched it.

## Architecture and limits

1. A separate `kryten-media-mcp` package uses the official MCP Python SDK with
   Streamable HTTP. It holds the TMDB credential, validates inputs, restricts
   requests to TMDB's API, caches bounded results, and sanitizes errors.
2. Kryten owns the MCP client and model tool-execution loop. Tools are converted
   to provider function schemas; the model requests a call, Kryten validates and
   executes it, and typed tool results are fed back for the final answer. Use
   configured Chat Completions/Responses modes; no LM Studio-native routing or
   server-side chat storage.
3. Opt-in initial deployment covers explicit registered-user pilot mentions.
   Observer, ambient relationship scoring and autonomous triggers remain unchanged.
   Bound tool calls, rounds, result size and total elapsed time. Preserve provider
   sampling/fallback and reserve context space for tool results.
4. Tool requests/results remain provisional generation evidence. Only validated,
   actually observed public final answers enter portable conversation history.
   Recheck erasure/profile fences around tool execution and final dispatch.
5. Record exact provider roles, tool names/arguments/results, provenance and timing
   in existing prompt evidence. Never pass credentials to the model or log them.
   Treat API text as untrusted data. No new fact-memory writes or playback actions.

## Secrets and deployment

Inspect webqueue's deployed config/mounts privately and copy only its TMDB secret
into a restricted environment file for the new service. Give MCP its own generated
client credential. Bind only to the existing private container network; don't
publish the MCP port publicly. Preserve webqueue's configuration and runtime.
Use a restartable managed container and scoped pilot image/config updates, with
saved previous containers/launcher/config for rollback. Preserve personality,
relationships, conversation history, model, timeout and generation settings.

## Validation and rollout

- Test input/output bounds, movies vs TV, remake/year ambiguity, no results,
  malformed upstream responses, cache/timeout/rate limits and authentication.
- Test actual MCP discovery and calls over HTTP using the official client.
- Test model tool-call parsing, malformed/disallowed calls, round limits, provider
  fallback, result provenance, request roles, privacy fences and partial delivery.
- Probe the installed LFM2 model for automatic search/details selection and a final
  answer. Do not assume advertised model/tool compatibility is sufficient.
- Use existing credentials for bounded real TMDB searches/details and an end-to-end
  private synthetic bot request. Never publish synthetic comparison chat.
- Enable the pilot only after checks pass; record limitations, evidence and exact
  rollback steps. Keep unsupported capabilities out of active configuration.

## References

- https://modelcontextprotocol.io/docs/learn/server-concepts
- https://github.com/modelcontextprotocol/python-sdk
- https://lmstudio.ai/docs/developer/openai-compat/tools
- https://developer.themoviedb.org/docs/search-and-query-for-details
