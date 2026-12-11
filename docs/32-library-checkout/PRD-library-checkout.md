# Library search and confirmed paid queueing

## 1. Executive Summary
Let registered Channel-Z users ask FaxHeadroom whether a title is in the Webqueue library, request a standard paid FIFO queue placement, see an exact price, and confirm using either `FaxHeadroom confirm A7K2` or the whole message `A7K2` (case insensitive). Implementation is authorized on feature branches, followed by tested merges to main and deployment.

## 2. Problem Statement
TMDB metadata does not establish local availability. Models cannot authorize spending, choose an account, invent prices, or reliably handle retry semantics. The current economy queue path also separates debit from its idempotency record.

## 3. Goals & Success Metrics
Use the actual Webqueue catalog, not CyTube saved-library results. Resolve ambiguity before quoting one item. Quotes last 120 seconds and show exact Zcoin price without balances. No charge for already playing/queued items. Repeated or concurrent confirmations produce one charge and one queue item. Restart, lost response, price change, cancellation, expiry, wrong actor and forged context tests pass on SQLite and PostgreSQL. Ordinary conversation and verified TMDB behavior remain working.

## 4. User Stories
A user asks whether we have a title and receives bounded matching editions/episodes. The user chooses one and asks to queue it. FaxHeadroom quotes the item and price, supplies a short code and deadline, then submits only after a fresh confirmation from that registered account in this room. The user can cancel or ask status. Another user's identical code or a quoted/pasted code inside prose cannot authorize a purchase.

## 5. Technical Architecture
Webqueue owns catalog visibility, event locks, quote/purchase persistence and queue placement. Economy owns atomic spending, refunding, daily counters and cooldowns. Add an optional Webqueue command consumer using KrytenClient on `kryten.webqueue.command`; API Gateway remains an authenticated HTTP-to-NATS bridge. A separately credentialed MCP library adapter calls scoped Gateway routes. Existing TMDB tools stay read-only.

The trusted LLM broker signs short-lived actor context derived from the live event: normalized account, bot, channel/domain, source event ID/time, operation and canonical argument digest. Model-provided identity, price and context are rejected. Context is verified at Gateway and Webqueue. Confirmation/cancel/status routing precedes conversational mention/cooldown filtering while retaining bot/ignored-user/registration/erasure fences. Exact whole-message code matching uses the pending quote owned by that actor. Model interpretation is confined to search and item selection; final transactional replies are deterministic.

Quotes bind item identity, duration, tier, price, account, bot and room. A durable compare-and-set state machine records side effects before dispatch: quoted, processing, charged, enqueue_pending, queued, cancelled, expired, failed, refunded, review_required. Stable request IDs cross all retries. Economy atomically validates current price, account eligibility, daily limit and cooldown, claims the request ID, debits, writes the ledger and increments the original day's counter. Refund atomically reverses the original charge once, including lifetime totals and original-day counter. Replayed IDs must match actor/channel/tier/expected price. Ambiguous enqueue outcomes remain pending for reconciliation; never blindly re-add or refund. A success receipt requires observed queue UID evidence.

## 6. Dependencies
Capture the already deployed TMDB/portable-history/personality/shared-client/Robot prerequisites as reviewable commits without touching unrelated original working-tree changes. Economy needs its existing PostgreSQL migration implementation. Retain current Git ownership for the MCP package (ecosystem repository). Feature branches are `feature/library-queue-checkout` in isolated checkouts under `.work/library-queue-checkout`; original working trees are preserved. LOE: 32?52 hours (4?7 engineering days).

## 7. Security & Privacy
Public checkout is explicitly approved; never return balances in tools or chat. Independently scoped bearer token and signing key are environment-only secrets. Restrict one configured channel and fixed private endpoints; bound queries/results, reject unknown fields and URLs. Fresh registered live actors only. Short-lived signed context binds every action to arguments. Do not log secrets or raw authorization headers. No live production spend in acceptance tests.

## 8. Rollout Plan
Disabled by default. Run formatting, lint, types and full suites per affected repository plus fault/concurrency tests with staged funded accounts, PostgreSQL and fake playback dependencies. Merge tested branches in dependency order. Build images from merged revisions; archive hashes/config and rollback instructions. Deploy owner services and Gateway before adapter and opt-in LLM. Production validation is restricted to search/quote/cancel/status and existing health/chat checks. Preserve existing config and data. Roll back by disabling checkout first and reverting images; keep forward migrations and unresolved transaction records for reconciliation.

## 9. Future Enhancements
Additional queue tiers and multi-item purchases require a separate plan. Operator reconciliation can be expanded after measured need.

## 10. Open Questions
None blocking. Public checkout, two-minute codes, both confirmation formats, FIFO-only scope, branch/merge/deploy, and staged monetary validation are approved. Implementation must document any remaining reliability limits rather than claim exactly-once delivery without queue evidence.
