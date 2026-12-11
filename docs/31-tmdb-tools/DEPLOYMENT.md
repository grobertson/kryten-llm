# TMDB tools pilot — 2026-12-01

The [plan](PLAN.md) is implemented and enabled on Chandra's existing pilot.
The [configuration guide](README.md) describes the request flow and limits.

## Running services

| Worker | Container | Image | Image ID |
|---|---|---|---|
| Shared MCP | `kryten-v2-pilot-media` | `localhost/kryten-media-mcp:tmdb-v1` | `3cb58ae245685cd68bbce3342c68fa8962a79fd6966f54e747c0430b82146331` |
| LLM | `kryten-v2-pilot-llm` | `localhost/kryten-v2-pilot:tmdb-tools-v1` | `213fd1dafcef7297bc1497991fcdf63bddf3572d9a75bf8475bcb897087a4886` |

The launcher starts the shared worker before the LLM. Both use the private pilot
network. MCP has the alias `kryten-media-mcp`, no host port, a read-only root
filesystem, nonroot UID/GID 65532, dropped capabilities and no-new-privileges.
Both restart unless stopped. Dependency checks pass in both images. Seven deployed
LLM source files match the workspace SHA-256 hashes.

Only `media_tools` was enabled: two calls, two follow-up rounds, five-second MCP
timeout, thirty-second follow-up deadline, and 6,000 characters reserved for tool
messages. The first model request retains its normal provider timeout; the
thirty-second deadline starts after a tool call is requested. The LFM2 model,
160-second provider timeout, sampling, Chat Completions mode, fallback, Observer,
conversation, triggers and other settings are preserved.

The TMDB credential was copied privately from webqueue's root-readable config into
`settings/media.env` (0600). A separately generated MCP token is in that file and
the existing LLM environment file. The LLM never receives the TMDB credential.
No credential was printed, added to source control or included in model messages.
Webqueue remained running and its config file hash was unchanged.

Profile revision **6**, room sequence **89**, and the room vector were unchanged
across rollout. No relationship/profile resets or database migrations were needed.
The observation consumer resumed polling. Startup checks show one ready marker,
zero error types and zero retry markers. Unauthenticated MCP requests return 401;
authenticated SDK discovery and ping succeed from the running LLM worker.

## Verification

- Full LLM suite: **1,151 passed**, 30 skipped, 14 deselected. One existing logging
  test has a synchronous-test asyncio-marker warning.
- Final targeted protocol/reasoning suite: **56 passed**, including 13 standalone
  MCP tests and a new test proving a stalled model follow-up is cancelled at the
  deadline. The deadline test was added after the full regression run.
- New server/client files pass Ruff and Black; the client module passes mypy.
- Console: **37 passed**, TypeScript checks and packaging succeed. Packaged smoke
  passed twice. The build remains in
  `kryten-console/release/win-unpacked/Kryten Console.exe`.
- Real TMDB calls verify movie/year search, John Carpenter's director credit for
  *The Thing* (1982), distinct 1982/2011 candidates, and *Severance* as a TV title.
- Installed LFM2 executes search → details → final answer through the configured
  Chat Completions adapter. Private probes take approximately 2–6 seconds. The
  director answer is correct; Kryten appends TMDB attribution if the model omits
  it. Ambiguous-title probes present both versions without fetching details for
  an arbitrarily selected version. A greeting probe makes no tool call.
- The same lookup probes pass inside the deployed worker. No synthetic message
  was sent to public chat, and no synthetic facts or relationships were written.
  Natural mention traffic has not been used as the acceptance test.

The model sometimes offers versions without phrasing its final line as a question.
The policy requests clarification, but wording remains model dependent. Intent
detection can also miss unusual factual phrasing. The initial deployment advertises
tools only for eligible explicit mentions from registered users.

## Evidence and rollback

Remote stage:

`/opt/Devel/Kryten-Ecosystem/deploy/chandra-1/v2-pilot/build-tmdb-tools-v1/`

It contains scoped source archives, build recipes/logs, private synthetic probe
results, source hashes, runtime checks, rollout script and rollback helper.
The restricted `rollout/` directory holds the previous launcher/config/environment
and `validation.json`. It contains secrets and must stay private. Future image
builds exclude that directory from their build context.

The previous LLM is preserved, stopped, as
`kryten-v2-pilot-llm-before-tmdb-tools`, using `portable-history-v1`.
To restore it on Chandra:

```sh
sudo -n python3 /opt/Devel/Kryten-Ecosystem/deploy/chandra-1/v2-pilot/build-tmdb-tools-v1/rollback-tmdb.py
```

The helper keeps the new worker under a separate stopped name, restores the
previous launcher/config/environment without changing their modes, starts the
previous LLM, and stops MCP. Personality, databases, gateway, NATS and webqueue
remain running.

## Host reboot recovery — 2026-12-02

All nine current pilot containers stopped together at 18:10 PST on December 1
during host shutdown. The databases and application workers exited cleanly; none
was OOM-killed. Chandra subsequently rebooted twice. Its installed
`podman-restart.service` explicitly selects only `restart-policy=always`, whereas
the pilot containers use `unless-stopped`. As a result, the boot service skipped
the entire pilot. The historical rollback containers also use `unless-stopped`,
so broadening that global filter would start obsolete workers too.

The existing current containers were started without recreating them or running
`pilot.py up`, which regenerates configuration. Databases, gateway, MCP, the
connected room and the live observation consumer were verified healthy. LM Studio
advertised the configured model and completed a small private generation; no test
chat was published.

A dedicated root systemd unit, `kryten-v2-pilot.service`, is now enabled and active.
Its source is `scripts/systemd/kryten-v2-pilot.service` in the ecosystem workspace.
It invokes `scripts/manage-v2-pilot.py`, which starts exactly the nine current
container names in dependency order and waits for readiness. It never seeds
configuration or starts saved rollback workers. Existing Podman restart policies
continue handling process exits while the host is running.

```sh
sudo systemctl status kryten-v2-pilot.service
sudo systemctl start kryten-v2-pilot.service
sudo systemctl stop kryten-v2-pilot.service
sudo python3 /opt/Devel/Kryten-Ecosystem/scripts/manage-v2-pilot.py check --root /opt/Devel/Kryten-Ecosystem/deploy/chandra-1/v2-pilot
```

The unit passed `systemd-analyze verify`; enabling it executed its startup/readiness
path successfully against the restored stack, and a separate `check` also passed.
Only the nine current pilot containers are running. A host reboot was not performed
as part of this recovery. The source copies are preserved remotely under
`build-recovery-20261202/`.
