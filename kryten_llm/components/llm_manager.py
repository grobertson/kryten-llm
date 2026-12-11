"""Enhanced LLM API manager with multi-provider support and fallback.

Phase 3: Implements REQ-001 through REQ-007 and REQ-025 through REQ-032 for
resilient multi-provider LLM interactions with automatic fallback.
"""

import asyncio
import copy
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, List, Optional, cast

import aiohttp

from kryten_llm.models.config import LLMConfig, LLMProvider, RetryStrategy
from kryten_llm.models.phase3 import LLMRequest, LLMResponse

if TYPE_CHECKING:
    from kryten_llm.models.config import RoutingConfig

logger = logging.getLogger(__name__)

_THINK_OPEN_RE = re.compile(r"<think\s*>", re.IGNORECASE)
_THINK_CLOSE_RE = re.compile(r"</think\s*>", re.IGNORECASE)


def _validated_tool_calls(value: object) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 8:
        raise ValueError("Invalid tool-call list")
    calls = []
    seen = set()
    for call in value:
        if not isinstance(call, dict) or call.get("type") != "function":
            raise ValueError("Unsupported tool-call type")
        function = call.get("function", {})
        identity = call.get("id")
        if (
            not isinstance(identity, str)
            or not 0 < len(identity) <= 256
            or identity in seen
            or not isinstance(function, dict)
            or not isinstance(function.get("name"), str)
            or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", function["name"]) is None
            or not isinstance(function.get("arguments"), str)
            or len(function["arguments"]) > 4000
        ):
            raise ValueError("Invalid tool-call fields")
        seen.add(identity)
        calls.append(
            {
                "id": identity,
                "type": "function",
                "function": {
                    "name": function["name"],
                    "arguments": function["arguments"],
                },
            }
        )
    return calls


def _valid_messages(messages: list[dict]) -> bool:
    for item in messages:
        if not isinstance(item, dict) or item.get("role") not in (
            "system",
            "user",
            "assistant",
            "tool",
        ):
            return False
        if item["role"] == "assistant" and item.get("tool_calls"):
            _validated_tool_calls(item["tool_calls"])
            if item.get("content") is not None and not isinstance(item["content"], str):
                return False
        elif not isinstance(item.get("content"), str):
            return False
        if item["role"] == "tool" and not isinstance(item.get("tool_call_id"), str):
            return False
    return bool(messages)


def _responses_input(messages: list[dict]) -> list[dict]:
    items = []
    for message in messages:
        if message["role"] == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": message["tool_call_id"],
                    "output": message["content"],
                }
            )
        elif message.get("tool_calls"):
            if message.get("content"):
                items.append({"role": "assistant", "content": message["content"]})
            for call in message["tool_calls"]:
                items.append({"type": "function_call", "call_id": call["id"], **call["function"]})
        else:
            items.append(message)
    return items


def _split_reasoning(content: str) -> tuple[str, list[str]]:
    """Separate tagged model reasoning from public response text."""
    public_parts: list[str] = []
    reasoning_parts: list[str] = []
    cursor = 0

    while open_match := _THINK_OPEN_RE.search(content, cursor):
        public_parts.append(content[cursor : open_match.start()])
        close_match = _THINK_CLOSE_RE.search(content, open_match.end())
        if close_match is None:
            reasoning_parts.append(content[open_match.end() :])
            cursor = len(content)
            break
        reasoning_parts.append(content[open_match.end() : close_match.start()])
        cursor = close_match.end()

    public_parts.append(content[cursor:])

    public_content = "".join(public_parts)
    if not reasoning_parts:
        close_match = _THINK_CLOSE_RE.search(public_content)
        if close_match is not None:
            reasoning_parts.append(public_content[: close_match.start()])
            public_content = public_content[close_match.end() :]

    return public_content.strip(), [part.strip() for part in reasoning_parts if part.strip()]


class RateLimitError(Exception):
    """Raised when a provider returns HTTP 429 Too Many Requests.

    Carries the ``retry_after`` value parsed from the ``Retry-After`` response
    header (in seconds) when present, so the retry loop can honour it precisely
    rather than using a fixed back-off.
    """

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class EmptyCompletionError(ValueError):
    """A provider generated no public answer; fall back without repeating the request."""


@dataclass
class _ExtractorManagerConfig:
    """Minimal config for an isolated extractor ``LLMManager`` (Phase 7f).

    Provides only the three attributes the manager actually reads
    (``llm_providers``, ``default_provider_priority``, ``retry_strategy``) so a
    dedicated extractor connection can be built without any reference to the
    message-generation :class:`~kryten_llm.models.config.LLMConfig` (REQ-002).
    """

    llm_providers: Dict[str, LLMProvider]
    default_provider_priority: List[str] = field(default_factory=list)
    retry_strategy: RetryStrategy = field(default_factory=RetryStrategy)


class LLMManager:
    """Enhanced LLM manager with multi-provider support.

    Phase 3 enhancements:
    - Support multiple provider configurations (REQ-001)
    - Attempt providers in priority order with fallback (REQ-002)
    - Implement exponential backoff for retries (REQ-003)
    - Support provider selection by trigger (REQ-004)
    - Handle provider-specific errors gracefully (REQ-005)
    - Log provider selection and fallback decisions (REQ-006)
    - Support different provider types (REQ-007)
    """

    def __init__(self, config: LLMConfig):
        """Initialize with provider configurations.

        Args:
            config: LLM configuration containing provider settings
        """
        self.config = config
        self.providers: Dict[str, LLMProvider] = {}
        self._round_robin: bool = False
        self._rr_offset: int = 0
        self._load_providers()

        logger.info(
            f"LLMManager initialized with {len(self.providers)} providers: "
            f"{list(self.providers.keys())}"
        )

    @classmethod
    def for_extractor(
        cls,
        providers: Dict[str, LLMProvider],
        provider_priority: Optional[List[str]] = None,
        retry_strategy: Optional[RetryStrategy] = None,
        round_robin: bool = False,
    ) -> "LLMManager":
        """Build an *isolated* extractor manager (Phase 7f, REQ-001/REQ-002).

        The returned manager has its own provider map and priority list and
        shares no state with any message-generation manager. It is deliberately
        constructed from a minimal config so there is no path back to
        ``llm_providers`` / ``default_provider``.

        Args:
            providers: Dedicated extractor provider map.
            provider_priority: Optional priority order for the extractor providers.
            retry_strategy: Optional retry/backoff strategy.
            round_robin: Rotate starting provider on each call to spread load evenly.
        """
        cfg = _ExtractorManagerConfig(
            llm_providers=dict(providers),
            default_provider_priority=list(provider_priority or []),
            retry_strategy=retry_strategy or RetryStrategy(),
        )
        instance = cls(cast(LLMConfig, cfg))
        instance._round_robin = round_robin
        return instance

    def _load_providers(self) -> None:
        """Load and validate provider configurations.

        REQ-001: Support multiple provider configurations.
        SEC-001: Resolve environment variable references in API keys.
        """
        for provider_name, provider_config in self.config.llm_providers.items():
            # SEC-001: Resolve API key environment variables
            api_key = self._resolve_api_key(provider_config.api_key)

            # Store resolved provider
            provider_config.api_key = api_key
            self.providers[provider_name] = provider_config

            logger.debug(
                f"Loaded provider: {provider_name} "
                f"(type={provider_config.type}, model={provider_config.model}, "
                f"priority={provider_config.priority})"
            )

    def _resolve_api_key(self, api_key: str) -> str:
        """Resolve environment variable references in API key.

        SEC-001: Support ${ENV_VAR} syntax for secure key storage.

        Args:
            api_key: API key string (may contain ${ENV_VAR})

        Returns:
            Resolved API key value
        """
        if api_key.startswith("${") and api_key.endswith("}"):
            env_var = api_key[2:-1]
            resolved = os.getenv(env_var, "")
            if not resolved:
                logger.warning(f"Environment variable {env_var} not set, using empty string")
            return resolved
        return api_key

    def _get_provider_priority(self, preferred_provider: Optional[str]) -> List[str]:
        """Get ordered list of providers to try.

        REQ-002: Attempt providers in priority order.
        REQ-004: Support preferred provider for triggers.

        Args:
            preferred_provider: Preferred provider name (from trigger)

        Returns:
            Ordered list of provider names to attempt
        """
        # 1. Establish base order from configuration
        base_order: List[str] = []
        if self.config.default_provider_priority:
            # Use configured order, filter to existing providers
            base_order = [
                name for name in self.config.default_provider_priority if name in self.providers
            ]

        # 2. Append any remaining providers sorted by priority field
        remaining = [name for name in self.providers if name not in base_order]
        if remaining:
            base_order.extend(sorted(remaining, key=lambda x: self.providers[x].priority))

        # 3. If preferred provider specified and exists, move it to the front
        if preferred_provider and preferred_provider in self.providers:
            if preferred_provider in base_order:
                base_order.remove(preferred_provider)
            return [preferred_provider] + base_order

        return base_order

    def route(
        self,
        signal: float,
        routing_config: "RoutingConfig",
        preferred_tier: str | None = None,
    ) -> list[str]:
        """Return the provider priority list for this turn (REQ-315–319, REQ-325–329).

        Priority order:
        1. ``preferred_tier`` (per-trigger override, REQ-325–326).
        2. Signal ≥ threshold → ``premium`` tier (REQ-316).
        3. Signal < threshold → ``economy`` tier (REQ-316).
        4. Tier empty / no tiers configured → default provider order (REQ-317/319).

        Args:
            signal:          Computed ContextSignal value (0–1).
            routing_config:  ``routing`` block from LLMConfig.
            preferred_tier:  Optional trigger-level tier override (REQ-325).

        Returns:
            Ordered list of provider names to attempt.
        """
        tiers = routing_config.tiers

        # REQ-325: Per-trigger override bypasses signal threshold.
        if preferred_tier is not None:
            if preferred_tier in tiers:
                tier_providers = [p for p in tiers[preferred_tier] if p in self.providers]
                if tier_providers:
                    return tier_providers
                # Tier configured but all providers are unknown — fall through.
            else:
                # REQ-327: unknown tier → warning + fall through to signal routing.
                logger.warning(
                    "Trigger preferred_tier '%s' not found in routing.tiers — "
                    "falling back to signal routing.",
                    preferred_tier,
                )

        # REQ-319: Empty tiers = single-tier (current behaviour).
        if not tiers:
            return self._get_provider_priority(None)

        # REQ-316: Signal-based tier selection.
        threshold = routing_config.signal_threshold
        if signal >= threshold and tiers.get("premium"):
            tier_providers = [p for p in tiers["premium"] if p in self.providers]
            if tier_providers:
                return tier_providers

        # REQ-317: Economy tier (also the fallback when premium is empty/all unknown).
        if tiers.get("economy"):
            tier_providers = [p for p in tiers["economy"] if p in self.providers]
            if tier_providers:
                return tier_providers

        # REQ-317: All tiers exhausted — use default order.
        return self._get_provider_priority(None)

    async def generate_response(
        self,
        request: LLMRequest | str,
        user_prompt: Optional[str] = None,
        **kwargs,
    ) -> Optional[LLMResponse]:
        """Generate response with automatic provider fallback.

        REQ-002: Attempt providers in priority order until success.
        REQ-006: Log provider selection and fallback decisions.
        REQ-032: Graceful degradation when all providers fail.

        Args:
            request: LLM request object OR system prompt string (deprecated)
            user_prompt: User prompt string (only if request is system prompt)
            **kwargs: Additional arguments (e.g., provider_name) for deprecated call style

        Returns:
            LLM response or None if all providers failed
        """
        # Handle deprecated calling convention
        if isinstance(request, str):
            logger.warning(
                "Deprecated calling convention for generate_response detected. "
                "Use LLMRequest object instead of (system_prompt, user_prompt, provider_name=...)."
            )
            provider_name = kwargs.get("provider_name")
            request = LLMRequest(
                system_prompt=request,
                user_prompt=user_prompt or "",
                preferred_provider=provider_name,
                # Use defaults for other fields or get from config if needed
                temperature=0.7,
                max_tokens=500,
            )

        # Sprint 15: explicit provider_list from tier routing takes precedence (REQ-315).
        if request.provider_list:
            provider_order = [p for p in request.provider_list if p in self.providers]
            if not provider_order:
                # All listed providers unknown — fall back to default order.
                logger.warning(
                    "provider_list %s contains no known providers; falling back to default order.",
                    request.provider_list,
                )
                provider_order = self._get_provider_priority(request.preferred_provider)
        else:
            provider_order = self._get_provider_priority(request.preferred_provider)

        # Round-robin: rotate the provider list so each call starts at the next provider.
        if self._round_robin and len(provider_order) > 1:
            offset = self._rr_offset % len(provider_order)
            self._rr_offset += 1
            provider_order = provider_order[offset:] + provider_order[:offset]

        errors = []

        # REQ-006: Log provider selection
        logger.info(f"Attempting {len(provider_order)} providers in order: {provider_order}")

        for provider_name in provider_order:
            if provider_name not in self.providers:
                logger.warning(f"Provider {provider_name} not found, skipping")
                continue

            provider = self.providers[provider_name]

            try:
                # REQ-003: Try provider with retries and exponential backoff
                response = await self._try_provider(provider, provider_name, request)

                # REQ-006: Log successful provider
                logger.info(
                    f"LLM response generated using provider: {provider_name} "
                    f"(model={response.model_used}, time={response.response_time:.2f}s, "
                    f"tokens={response.tokens_used}, reasoning_tokens={response.reasoning_tokens}, "
                    f"finish_reason={response.finish_reason})"
                )

                return response

            except Exception as e:
                # REQ-031: Log provider failure with context
                error_msg = f"Provider {provider_name} failed: {type(e).__name__}: {str(e)}"
                logger.warning(error_msg)
                errors.append(error_msg)

                # Continue to next provider (fallback)
                continue

        # REQ-032: All providers failed - log comprehensive error
        logger.error(
            f"All {len(provider_order)} LLM providers failed. " f"Errors: {'; '.join(errors)}"
        )
        return None

    async def _try_provider(
        self, provider: LLMProvider, provider_name: str, request: LLMRequest
    ) -> LLMResponse:
        """Attempt to get response from a single provider with retries.

        REQ-003: Implement exponential backoff for retries.
        REQ-005: Handle provider-specific errors gracefully.

        Args:
            provider: Provider configuration
            provider_name: Provider identifier
            request: LLM request

        Returns:
            LLM response

        Raises:
            Exception: If all retry attempts fail
        """
        retry_delay = self.config.retry_strategy.initial_delay
        last_exception: Exception | None = None

        for attempt in range(provider.max_retries + 1):  # +1 for initial attempt
            try:
                # Attempt the request
                response = await self._call_provider(provider, provider_name, request)

                # Success
                if attempt > 0:
                    logger.info(f"Provider {provider_name} succeeded on attempt {attempt + 1}")
                return response

            except RateLimitError as e:
                # 429 rate-limited: honour Retry-After header or configured minimum delay.
                last_exception = e
                if attempt < provider.max_retries:
                    delay = (
                        e.retry_after
                        if e.retry_after is not None
                        else self.config.retry_strategy.rate_limit_delay
                    )
                    logger.warning(
                        f"Provider {provider_name} rate limited "
                        f"(attempt {attempt + 1}/{provider.max_retries + 1}). "
                        f"Backing off {delay:.0f}s..."
                    )
                    await asyncio.sleep(delay)
                else:
                    logger.warning(
                        f"Provider {provider_name} rate limited; "
                        f"max retries ({provider.max_retries}) exceeded"
                    )
                    raise

            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                # REQ-005: Handle transient errors with retry
                last_exception = e

                if attempt < provider.max_retries:
                    # REQ-003: Exponential backoff
                    logger.debug(
                        f"Provider {provider_name} attempt {attempt + 1} failed: {e}. "
                        f"Retrying in {retry_delay:.1f}s..."
                    )

                    await asyncio.sleep(retry_delay)

                    # Calculate next delay with exponential backoff
                    retry_delay = min(
                        retry_delay * self.config.retry_strategy.multiplier,
                        self.config.retry_strategy.max_delay,
                    )
                else:
                    # Max retries exceeded
                    logger.warning(f"Provider {provider_name} failed after {attempt + 1} attempts")
                    raise

            except Exception as e:
                # REQ-005: Non-retryable errors (auth, invalid config, etc.)
                logger.error(
                    f"Provider {provider_name} non-retryable error: "
                    f"{type(e).__name__}: {str(e)}"
                )
                raise

        # Should not reach here, but handle edge case
        if last_exception:
            raise last_exception
        raise RuntimeError(f"Provider {provider_name} failed with unknown error")

    async def _call_provider(
        self, provider: LLMProvider, provider_name: str, request: LLMRequest
    ) -> LLMResponse:
        """Call LLM provider API.

        REQ-007: Support different provider types.

        Args:
            provider: Provider configuration
            provider_name: Provider identifier
            request: LLM request

        Returns:
            LLM response

        Raises:
            Exception: On API errors
        """
        start_time = time.time()

        # REQ-007: Route to provider-specific implementation
        if provider.type in ("openai", "openai_compatible", "openrouter"):
            response = await self._call_openai_provider(provider, provider_name, request)
        else:
            raise ValueError(f"Unsupported provider type: {provider.type}")

        response_time = time.time() - start_time
        response.response_time = response_time

        return response

    async def _call_openai_provider(
        self, provider: LLMProvider, provider_name: str, request: LLMRequest
    ) -> LLMResponse:
        """Call OpenAI-compatible provider API.

        REQ-007: Support OpenAI-compatible providers.
        REQ-024: Support provider-specific headers.
        SEC-001: Never log API keys.

        Args:
            provider: Provider configuration
            provider_name: Provider identifier
            request: LLM request

        Returns:
            LLM response

        Raises:
            aiohttp.ClientError: On HTTP errors
            asyncio.TimeoutError: On timeout
        """
        # Build request
        responses_api = provider.api_mode == "responses"
        endpoint = "responses" if responses_api else "chat/completions"
        url = f"{provider.base_url.rstrip('/')}/{endpoint}"

        # REQ-024: Support custom headers
        headers = {
            "Authorization": f"Bearer {provider.api_key}",
            "Content-Type": "application/json",
        }
        if provider.custom_headers:
            headers.update(provider.custom_headers)

        # Fall back to the provider's own sampling config when the request does
        # not override them (each provider honours its own settings).
        temperature = (
            request.temperature if request.temperature is not None else provider.temperature
        )
        max_tokens = request.max_tokens if request.max_tokens is not None else provider.max_tokens

        reasoning_effort = (
            request.reasoning_effort
            if request.reasoning_effort is not None
            else provider.reasoning_effort
        )
        messages = [
            {"role": "system", "content": request.system_prompt},
            {"role": "user", "content": request.user_prompt},
        ]
        if request.messages is not None:
            if not _valid_messages(request.messages):
                raise ValueError("Invalid reconstructed conversation messages")
            messages = request.messages
        payload: dict = {
            "model": provider.model,
        }
        if responses_api:
            payload.update(
                input=_responses_input(messages),
                max_output_tokens=max_tokens,
                store=False,
            )
            if reasoning_effort is not None:
                payload["reasoning"] = {"effort": reasoning_effort}
        else:
            payload["messages"] = messages
            payload[provider.token_limit_parameter] = max_tokens
            if reasoning_effort is not None:
                payload["reasoning_effort"] = reasoning_effort
        if temperature is not None:
            payload["temperature"] = temperature
        if request.tools:
            payload["tools"] = (
                [{"type": "function", **tool["function"]} for tool in request.tools]
                if responses_api
                else request.tools
            )
            payload["tool_choice"] = request.tool_choice or "auto"

        # Optional fields inherit per provider, including during fallback. Preserve zero values.
        for key in (
            "top_p",
            "top_k",
            "min_p",
            "presence_penalty",
            "frequency_penalty",
            "repeat_penalty",
            "seed",
        ):
            override = getattr(request, key)
            value = override if override is not None else getattr(provider, key)
            if value is not None:
                payload[key] = value

        request_parameters = {
            key: value for key, value in payload.items() if key not in ("messages", "input")
        }

        # Phase 7f: native structured-output constraint when requested (REQ-014).
        if request.response_format is not None:
            if responses_api:
                response_format = dict(request.response_format)
                if response_format.get("type") == "json_schema":
                    response_format = {
                        "type": "json_schema",
                        **response_format["json_schema"],
                    }
                payload["text"] = {"format": response_format}
            else:
                payload["response_format"] = request.response_format

        # SEC-001: Log without exposing API key
        logger.debug(
            f"Calling {provider_name}: model={provider.model}, "
            f"api_mode={provider.api_mode}, temp={temperature}, max_tokens={max_tokens}, "
            f"reasoning_effort={reasoning_effort}"
        )

        # DEBUG: Log full query payload when in DEBUG mode
        if logger.isEnabledFor(logging.DEBUG) and request.messages is None:
            # Create a safe payload copy for logging (without sensitive headers)
            debug_payload = payload.copy()
            safe_headers = {k: v for k, v in headers.items() if k.lower() != "authorization"}
            safe_headers["authorization"] = "Bearer ***REDACTED***"

            logger.debug(
                f"[{provider_name}] Full OpenAI request:\n"
                f"URL: {url}\n"
                f"Headers: {safe_headers}\n"
                f"Payload: {debug_payload}"
            )

        # Make API call
        timeout = aiohttp.ClientTimeout(total=provider.timeout_seconds)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, headers=headers, json=payload) as response:
                # REQ-005: Handle HTTP errors
                if response.status != 200:
                    error_text = await response.text()
                    if response.status == 429:
                        # Rate limited — parse Retry-After header when present.
                        ra_header = response.headers.get("Retry-After") or response.headers.get(
                            "retry-after"
                        )
                        retry_after: float | None = None
                        if ra_header:
                            try:
                                retry_after = float(ra_header)
                            except ValueError:
                                pass
                        raise RateLimitError(
                            f"HTTP 429 rate limited: {error_text[:200]}",
                            retry_after=retry_after,
                        )
                    # SEC-001: Don't log full error (may contain keys)
                    raise aiohttp.ClientError(f"HTTP {response.status}: {error_text[:200]}")

                data = await response.json()
                tool_calls = []

                if responses_api:
                    if data.get("status") == "failed" or data.get("error"):
                        raise ValueError("Responses API generation failed")
                    raw_content, reasoning_parts = self._parse_responses_output(data)
                    tool_calls = (
                        _validated_tool_calls(
                            [
                                {
                                    "id": item.get("call_id"),
                                    "type": "function",
                                    "function": {
                                        "name": item.get("name"),
                                        "arguments": item.get("arguments"),
                                    },
                                }
                                for item in data.get("output", [])
                                if item.get("type") == "function_call"
                            ]
                        )
                        if request.tools
                        else []
                    )
                    finish_reason = data.get("status")
                    incomplete_reason = (data.get("incomplete_details") or {}).get("reason")
                    if incomplete_reason:
                        finish_reason = incomplete_reason
                else:
                    if not data.get("choices"):
                        raise ValueError("Invalid API response: no choices returned")
                    choice = data["choices"][0]
                    message = choice["message"]
                    tool_calls = _validated_tool_calls(message.get("tool_calls"))
                    raw_content = message.get("content")
                    # Native reasoning-only responses may use null content.
                    if raw_content is None:
                        raw_content = ""
                    if not isinstance(raw_content, str):
                        raise ValueError("Invalid API response: message content is not text")
                    reasoning_parts = [
                        value.strip()
                        for key in ("reasoning_content", "reasoning")
                        if isinstance(value := message.get(key), str) and value.strip()
                    ]
                    finish_reason = choice.get("finish_reason")

                content, tagged_reasoning = _split_reasoning(raw_content)
                reasoning_parts.extend(tagged_reasoning)
                reasoning_parts = list(dict.fromkeys(reasoning_parts))
                if reasoning_parts:
                    logger.info(
                        "[%s] Model reasoning trace (model=%s):\n%s",
                        provider_name,
                        provider.model,
                        "\n".join(reasoning_parts),
                    )

                usage = data.get("usage", {})
                tokens = usage.get("total_tokens")
                prompt_tokens = usage.get("input_tokens" if responses_api else "prompt_tokens")
                completion_tokens = usage.get(
                    "output_tokens" if responses_api else "completion_tokens"
                )
                token_details = (
                    usage.get(
                        "output_tokens_details" if responses_api else "completion_tokens_details"
                    )
                    or {}
                )
                reasoning_tokens = token_details.get("reasoning_tokens")
                if tool_calls and not request.tools:
                    raise ValueError("Unexpected tool calls without enabled tools")
                if not content and not tool_calls:
                    raise EmptyCompletionError(
                        "No public answer "
                        f"(finish_reason={finish_reason}, completion_tokens={completion_tokens}, "
                        f"reasoning_tokens={reasoning_tokens}, max_tokens={max_tokens}, "
                        f"reasoning_effort={reasoning_effort}); check model reasoning controls "
                        "and generation budget"
                    )

                return LLMResponse(
                    content=content,
                    provider_used=provider_name,
                    model_used=provider.model,
                    tokens_used=tokens,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    finish_reason=finish_reason,
                    reasoning_tokens=reasoning_tokens,
                    request_parameters=request_parameters,
                    api_mode="responses" if responses_api else "chat_completions",
                    tool_calls=tool_calls,
                    request_messages=copy.deepcopy(messages) if request.tools else [],
                )

    @staticmethod
    def _parse_responses_output(data: dict) -> tuple[str, list[str]]:
        """Read only assistant output text as public; retain separate reasoning for logs."""
        output = data.get("output")
        if not isinstance(output, list):
            raise ValueError("Invalid Responses API response: output is not a list")
        public_parts: list[str] = []
        reasoning_parts: list[str] = []
        for item in output:
            if item.get("type") == "message" and item.get("role") == "assistant":
                for part in item.get("content", []):
                    if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                        public_parts.append(part["text"])
            elif item.get("type") == "reasoning":
                for key in ("content", "summary"):
                    parts = item.get(key, [])
                    if isinstance(parts, str):
                        reasoning_parts.append(parts)
                    elif isinstance(parts, list):
                        reasoning_parts.extend(
                            part["text"] for part in parts if isinstance(part.get("text"), str)
                        )
        return "\n".join(public_parts), reasoning_parts
