# Channel-Z library checkout deployment

Deployed to `chandra-1.local` on December 11, 2026. Feature branches were merged
to main and pushed. The ecosystem repository has no remote. This pilot uses
locally built wheels and Podman images; no PyPI publication or release tag was
required.

## Runtime source and versions

| Component | Runtime source commit | Package version |
| --- | --- | --- |
| kryten-py | `73b4e8b3f5c4c64379a86886534810f33dd29e7e` | `0.18.2+pilot.checkout` |
| Economy | `b99505e4a7bc945e4ed55e4f12965a1da8fc59c5` | `0.17.0` |
| Webqueue | `489cb820e2711cf87acddddbf1bd12a606b73c95` | `0.52.0` |
| API Gateway | `d942aa4c876cf896b2d17b66bbfa29696c9ba43c` | `0.12.0` |
| LLM | `b63a258e4f95f328e709fc0db86b16ad98fb1ce1` | `0.14.0` |
| Robot | `63e5954f31e9e969947efe49cab0db606fb99fcc` | `1.12.6+pilot.checkout` |

The library adapter uses ecosystem commit
`bbc8228ad018d32912d6f899837e29e2739e78b2`, MCP package `0.2.0`.
Later documentation commits do not require rebuilding these runtime artifacts.
The SDK local version preserves compatibility with the deployed personality
service's `<0.19` constraint. Personality was not rebuilt from its experimental
local checkout.

Images are `localhost/kryten-checkout-{economy,webqueue,gateway,robot,library}:20261211`
and `localhost/kryten-checkout-llm:20261211-v2`. Owner services use persistent
Quadlet image references. The pilot launcher uses the final LLM image, and its
lifecycle helper conditionally includes the library container.

## Validation

Full suites: LLM 1196 passed, 30 skipped, 14 deselected; Webqueue 630 passed,
23 skipped; Economy 974 passed, 59 skipped; SDK 162 passed; Robot 81 passed;
MCP 27 passed, 1 skipped. Final merged artifact acceptance used real isolated
PostgreSQL and NATS: 72 economy tests, 21 Webqueue tests and 5 transport/MCP
tests passed. Targeted typing and lint checks passed; this is not a claim that
unrelated legacy typing findings were resolved.

An independent SaveTheRobots connection exercised actual Channel-Z chat:

1. Asked whether the library had Father's Day Trailer Troma; received three matches.
2. Requested queuing and selected the trailer from the ambiguity choices.
3. Received the economy's exact quote, 116163 Z, with a confirmation code and expiry.
4. Cancelled and received a no-charge acknowledgement.
5. Requested status and received the cancelled state.

The quote was subsequently verified cancelled and its economy payment status was
`not_found`. No production confirmation or test charge was made. Both verbose
confirmation and bare-code confirmation are covered by automated intake tests;
paid confirmation, retries and refunds were validated with funded staging actors.

Live validation exposed two ingress issues: CyTube chat events omit the user's
rank, and bare codes contain no bot mention. Checkout now uses the already
admitted, actor-matched user proof, while the backend independently verifies
fresh registration. Exact bare codes pass the same registration, erasure and
source fences before ordinary mention/cooldown handling. Runtime disabling is
also honored by existing coordinator instances.

Robot's fresh roster command was required for registration checks and is deployed.
The pilot readiness command reports all ten expected containers. Active profile
revision `6` was preserved; the room sequence advanced from `5326` to `5333`.
TMDB, ordinary model routing and portable history remain active.

## Operations and rollback evidence

Protected deployment evidence is under:

```text
/opt/Devel/Kryten-Ecosystem/deploy/chandra-1/v2-pilot/build-library-checkout-v1/
```

`before/` contains original configuration, environment files, Quadlets, launcher,
lifecycle helper, image metadata and a full Webqueue database dump. Access is
restricted to root. Validation records include `pilot-final.json`,
`preservation-validation.json`, `no-charge-validation.json` and
`live-chat-validation-v2.log`. Never publish environment files or credentials.

PostgreSQL migration `catalog/db/sql/003_chat_checkout.sql` was applied as the
database owner. The runtime role `kryten` was granted SELECT, INSERT, UPDATE and
DELETE on `queue.checkout_quotes`; the existing history grants cover its new
nullable request-ID column. Economy required no new migration.

The library adapter has only its MCP token, scoped Gateway token and Gateway URL.
It has no actor-signing secret or TMDB credential, exposes no host ports, and
runs with a read-only root filesystem and dropped capabilities.

For rollback, first disable LLM checkout and stop the library adapter, then disable
Gateway/Webqueue checkout and restore backed-up images/configuration. Keep forward
migrations and transaction records. Reconcile pending payments using the new
owner code before downgrading economy. Stopped prior LLM/library containers are
retained for rollback; do not start them alongside the active instances.
See [OPERATIONS.md](OPERATIONS.md) for reconciliation and credential separation.
