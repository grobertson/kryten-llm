# Reasoning controls and reasoning-only fallback

## Problem and scope

The V2 FaxHeadroom pilot can exhaust its generation budget inside a reasoning
block and return no public text. The manager currently accepts this as success,
and chat processing overrides routed provider budgets with the default provider's
settings. There is no request control for reasoning effort.

## Required behavior

- Preserve existing Chat Completions defaults and add opt-in Responses requests
  with model-supported reasoning effort, explicit token accounting, and no remote
  conversation state.
- Keep reasoning in existing diagnostic logs and separate it from public text.
- Treat reasoning-only/empty output as a non-retryable provider failure and use
  existing fallback. Keep generation budgets and total timeouts explicit.
- Let routed providers own their settings unless a caller explicitly overrides
  them. Permit longer configured generation limits and optional temperature
  omission for reasoning models.
- Preserve structured-output requests and existing HTTP retry/rate-limit handling.
- Record finish reason and reasoning-token usage when returned by the backend.

## Verification and limits

Use stubbed HTTP completions to verify both endpoints, effort inheritance and
override, native and tagged reasoning separation, truncated reasoning, fallback
with distinct provider budgets, structured output, and usage. Run the existing
service/configuration checks. No live pilot change is required for this patch.
An effort level is not a portable hard reasoning-token cap. Document the actual
LM Studio endpoint contract and the need to check the installed runtime/model.
