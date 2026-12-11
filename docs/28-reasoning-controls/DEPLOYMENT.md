# Pilot deployment verification

## Current image: sampling controls

Deployed `localhost/kryten-v2-pilot:sampling-controls-v1`, image `7055e75f0703`,
derived from the preceding reasoning-controls image with scoped changes to the
provider class, request/response models, manager, service reporting, and provider
listing. The launcher selects this image. The previous container is retained as
`kryten-v2-pilot-llm-before-sampling-controls`; its launcher backup is
`build-sampling-controls/pilot-before.py`. Live sampling values were not retuned.

The service management RPC exposes all seven new optional controls. The active
LFM2 request still sends temperature 0.8 and max_tokens 4096; optional controls are
null and omitted until configured. Successful prompt records now include actual
outgoing generation fields and retain caller overrides separately.

A candidate validation against LFM2 with the full configured prompt explicitly
sent top_p 0.9, top_k 40, min_p 0.05, presence/frequency penalties 0, repeat_penalty
1.1, and seed 42. The correct arithmetic answer arrived in 1.97 seconds and its
response snapshot contained those exact values. These settings existed only in
the validation process. After activation, the live management RPC and a mocked
HTTP payload capture inside the deployed container verified the unchanged active
values and the new snapshot support without exposing credentials or chat prompts.

## Current primary: LFM2

At the operator's request, replaced Qwen with
`huihui-lfm2-24b-a2b-abliterated-i1`. The pilot uses Chat Completions with no
reasoning-effort parameter, the existing 4096-token limit and 160-second timeout.
Gemma remains the fallback. The service image and launcher are unchanged.
The previous Qwen configuration is retained remotely in
`build-reasoning-controls/llm-before-lfm.json`.

Two direct primary-only checks with the 10,907-character configured system prompt
returned public answers in 2.44 and 1.02 seconds, respectively, with zero reasoning
tokens. Arithmetic was correct (84); the second reply was an umbrella slogan.
The restarted pilot's management RPC confirmed LFM2 as its active primary and the
160-second timeout. No test chat messages were published or memory written.

The following section records the earlier Qwen deployment and its limitations.

## Previous Qwen deployment

Deployed on Chandra's `kryten-v2-pilot-llm` as
`localhost/kryten-v2-pilot:reasoning-controls-v1` (image `034bb156b6d9`).
The image derives from the running `qwen-reasoning` image. Only the manager,
request/response models, provider configuration class, and chat sampling override
were changed. Existing persona, memory, and Observer code were retained.
The pilot launcher now selects this image.

Active primary: Qwen3.6 35B A3B HauhauCS, Responses API, low effort, 4096 total
generation tokens, **160 seconds** total timeout per the operator's request.
Fallback: the already-loaded Gemma 4 26B A4B Ultra Uncensored Heretic, Chat
Completions, 512 tokens, 60 seconds. No automatic budget growth was added.

Verification:

- Before activation, the actual model answered 12 times 7 correctly with the
  existing 11,010-character system prompt in 104.74 seconds: 1091 output tokens,
  including 1082 reasoning tokens. Public output contained only the answer.
- An umbrella-slogan probe hit the then-configured 120-second timeout. This
  establishes that low effort does not guarantee bounded reasoning on this model;
  its LM Studio metadata does not advertise effort controls.
- Two forced-timeout fallback probes passed in the disposable candidate process.
- The same two probes passed inside the deployed container with its actual
  config and a 10,907-character system prompt. Only these probe processes used
  a one-second Qwen timeout. Gemma answered in 2.98 and 1.65 seconds total,
  including that timeout; arithmetic was correct and reasoning was not exposed.
- After applying the operator's 160-second timeout, the restarted service
  answered `providers.list`; active settings confirmed Responses, low, 4096,
  and 160. The earlier model probes were not repeated at the new timeout.
- No synthetic chat messages were published and these probes did not write memory.

Rollback assets remain on Chandra:

- Stopped container: `kryten-v2-pilot-llm-before-reasoning-controls`.
- Original config and launcher: `build-reasoning-controls/llm-before.json` and
  `build-reasoning-controls/pilot-before.py` under the pilot deployment directory.

To roll back, stop and rename the current container, restore the saved config and
launcher, rename the saved container to `kryten-v2-pilot-llm`, and start it. Keep
the failed candidate for diagnosis. Other bot stacks were not restarted.
