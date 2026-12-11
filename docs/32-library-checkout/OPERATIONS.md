# Library checkout operations

Build and deploy local wheels and container images. This pilot does not require a
PyPI publication. Default configuration leaves checkout disabled in every service.

Enable Webqueue's `checkout` command consumer on production economy NATS. Apply
Webqueue's owner migration `catalog/db/sql/003_chat_checkout.sql` before enabling
the consumer on PostgreSQL. SQLite uses its existing forward migration runner.
Economy has no new migration: it uses its existing request, ledger and daily tables.

Set an independently generated `KRYTEN_CHECKOUT_SIGNING_SECRET` (at least32bytes)
in LLM, Gateway and Webqueue. Set a separate `KRYTEN_CHECKOUT_GATEWAY_TOKEN` in
Gateway and the library adapter, and a third `KRYTEN_LIBRARY_MCP_TOKEN` in adapter
and LLM. Keep these in protected environment files. The TMDB process receives none
of these credentials. Never use a general Gateway API key for the library adapter.

Run `python -m kryten_media_mcp.library_server` in a private container with
`KRYTEN_CHECKOUT_GATEWAY_URL` set to the Gateway origin. Its `/mcp` endpoint is
private and bearer authenticated. Connect its networks to the pilot and Gateway.
The LLM `library_checkout` configuration points to this separate endpoint; its
optional `provider` refers to an existing provider, preserving ordinary routing.

Quotes expire after120seconds. The same registered requester may send either
`FaxHeadroom confirm A7K2` or the whole message `A7K2`, case insensitive. Cancellation
is `FaxHeadroom cancel A7K2`; status is `FaxHeadroom status`. Transaction replies
are deterministic, bounded public messages without balances. A changed price
requires a new quote and confirmation. Requests remain tied to stable request IDs.

Unknown payment responses are reconciled using the economy's durable payment ID.
Unknown playlist insertion responses are never blindly repeated or refunded.
They enter `review_required`; the user's next purchase is blocked until resolved.
An operator can inspect the actual playlist, then adopt its observed UID:

```sh
python -m kryten_webqueue.checkout_reconcile --config /etc/kryten-webqueue/config.json --request-id UUID --uid 123
```

Run this inside the Webqueue container with its existing mounted configuration
and environment. It verifies the original payment, exact media and fresh UID,
rejects UIDs already assigned to another payment, restores FIFO positioning and
records the receipt. It never charges or adds another item. An absent/ambiguous UID
requires operator investigation; do not infer absence from one stale snapshot.

Rollback: disable LLM checkout first, stop the library adapter, disable Webqueue
and Gateway checkout, and restore backed-up images/configuration. Keep forward
migrations, quotes and unresolved payments. Reconcile pending transactions with the
new owner code before downgrading economy; its prior spend path lacks atomic retry
handling. Keep existing TMDB, model routing, personality and portable history settings.

Acceptance uses disposable `checkout_stage` PostgreSQL and isolated NATS with funded
test accounts and synthetic playback. Production validation is limited to search,
quote, cancel, status and health. Never confirm a production payment as a test.
