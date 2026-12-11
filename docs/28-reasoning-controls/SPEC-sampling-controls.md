# Optional sampling controls and resolved reporting

Expose top-p, top-k, min-p, presence/frequency/repetition penalties and seed on
provider configuration and request overrides. Keep defaults omitted for backward
compatibility, validate provider values, preserve zero, and resolve settings anew
for each fallback provider. Use LM Studio's `repeat_penalty` wire name. Extensions
remain explicitly opt-in for backends that support them.

Capture the generation fields at payload construction and return the successful
attempt's snapshot with the response. Prompt inspection reports this snapshot
under `request` and retains the old caller-only values as `request_overrides`.
Exclude prompts and credentials, and do not reconstruct settings from mutable
configuration after the HTTP call. Verify both API payloads, zero overrides,
provider inheritance, fallback isolation, defaults, validation and metadata.
