# A3 and A4 implementation

## Durable transport

The shared SDK branch is `feature/durable-jetstream`. Version 0.18.0 adds
`KrytenClient.publish_jetstream` and `bind_jetstream_consumer`. Provision the
stream and explicit-ack durable separately. The producer passes the A1
observation ID as its publish key. A timeout leaves the producer uncertain
whether the broker accepted the publication. Retry with the identical key and
payload. The consumer confirms an ack after its own commit. The A5 database
receipt remains the source of application idempotency when the stream's
deduplication window expires.

The isolated broker check deliberately loses the first receipt after a
successful broker write, retries the publish, verifies one stream message,
and restarts the worker connection before acknowledging the redelivered item.
[SDK usage](../../../kryten-py/LIBRARY_REFERENCE.md#durable-jetstream-transport)

## Evaluator and profiles

The sibling `kryten-personality` repository uses branch
`feature/facet-evaluator-profiles`. Its portable compiler and evaluator match
the six frozen ManicPixie cases. The PostgreSQL store serializes profile
activations per bot, retains embedded pack definitions and resolved historical
state, detects stale writes, and returns the original activation receipt on
retry. The integration fixture uses two synthetic bots and concurrent edits,
then reopens the connection pool to check persistence.
[Personality core](../../../kryten-personality/README.md)

## A5 handoff

Use the active profile revision and its resolved facet definition as the input
to the state journal. Bind the explicit-ack consumer in the worker. Add durable
intake receipts and pending jobs, then atomically commit the state projection,
transition, and outbox with revision and erasure checks. A3 broker receipts and
A4 profile activation receipts cover different operations. A5 must deduplicate
and persist each applied state transition independently.
