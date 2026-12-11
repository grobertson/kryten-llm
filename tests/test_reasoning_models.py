"""HTTP contract regressions for reasoning models and provider fallback."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pydantic import ValidationError

from kryten_llm.components.llm_manager import EmptyCompletionError, LLMManager
from kryten_llm.models.config import LLMProvider
from kryten_llm.models.phase3 import LLMRequest, LLMResponse


@pytest.fixture
def http_stub():
    """Provide queued HTTP JSON responses and capture the real manager payloads."""

    def stub(*responses):
        contexts = []
        for data in responses:
            response = AsyncMock()
            response.status = 200
            response.json.return_value = data
            context = AsyncMock()
            context.__aenter__.return_value = response
            contexts.append(context)
        session = AsyncMock()
        session.__aenter__.return_value = session
        session.post = Mock(side_effect=contexts)
        return session

    return stub


def chat_response(content="Public answer", **message_fields):
    return {
        "choices": [{"message": {"content": content, **message_fields}, "finish_reason": "stop"}],
        "usage": {
            "total_tokens": 1030,
            "prompt_tokens": 900,
            "completion_tokens": 130,
            "completion_tokens_details": {"reasoning_tokens": 120},
        },
    }


def responses_response():
    return {
        "status": "completed",
        "output": [
            {
                "type": "reasoning",
                "content": [{"type": "reasoning_text", "text": "native trace"}],
                "summary": [{"type": "summary_text", "text": "brief summary"}],
            },
            {"type": "function_call", "arguments": "never public"},
            {
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "output_text", "text": "<think>tagged trace</think>Public answer"},
                ],
            },
        ],
        "usage": {
            "total_tokens": 1030,
            "input_tokens": 900,
            "output_tokens": 130,
            "output_tokens_details": {"reasoning_tokens": 120},
        },
    }


@pytest.mark.asyncio
async def test_legacy_payload_has_no_reasoning_controls(llm_config, http_stub):
    manager = LLMManager(llm_config)
    session = http_stub(chat_response())
    with patch("aiohttp.ClientSession", return_value=session):
        result = await manager.generate_response(LLMRequest("System", "User"))
    assert result.content == "Public answer"
    call = session.post.call_args
    assert call.args == ("http://localhost:8000/chat/completions",)
    assert call.kwargs["json"] == {
        "model": "test-model",
        "temperature": 0.8,
        "max_tokens": 256,
        "messages": [{"role": "system", "content": "System"}, {"role": "user", "content": "User"}],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("api_mode", ["chat_completions", "responses"])
@pytest.mark.parametrize("override", [False, True])
async def test_effort_and_sampling_follow_provider_or_request(
    llm_config, http_stub, api_mode, override, caplog
):
    provider = llm_config.llm_providers["test"]
    provider.api_mode = api_mode
    provider.base_url = "http://localhost:1234/v1/"
    provider.reasoning_effort = "low"
    provider.temperature = None
    provider.max_tokens = 16384
    provider.timeout_seconds = 300
    provider.token_limit_parameter = "max_completion_tokens"
    manager = LLMManager(llm_config)
    request = LLMRequest("System", "User")
    if override:
        request.reasoning_effort = "high"
        request.max_tokens = 8192
        request.temperature = 0.5
    data = (
        responses_response()
        if api_mode == "responses"
        else chat_response("<think>tagged trace</think>Public answer", reasoning="native trace")
    )
    session = http_stub(data)
    caplog.set_level("INFO", logger="kryten_llm.components.llm_manager")
    with patch("aiohttp.ClientSession", return_value=session) as factory:
        result = await manager.generate_response(request)
    payload = session.post.call_args.kwargs["json"]
    effort = "high" if override else "low"
    budget = 8192 if override else 16384
    if api_mode == "responses":
        assert session.post.call_args.args[0] == "http://localhost:1234/v1/responses"
        assert payload["reasoning"] == {"effort": effort}
        assert payload["max_output_tokens"] == budget
        assert payload["store"] is False
        assert "messages" not in payload
        assert payload["input"][0] == {"role": "system", "content": "System"}
        assert "brief summary" in caplog.text
        assert result.finish_reason == "completed"
    else:
        assert payload["reasoning_effort"] == effort
        assert payload["max_completion_tokens"] == budget
        assert "max_tokens" not in payload
        assert result.finish_reason == "stop"
    if override:
        assert payload["temperature"] == 0.5
    else:
        assert "temperature" not in payload
    assert factory.call_args.kwargs["timeout"].total == 300
    assert result.content == "Public answer"
    assert result.tokens_used == 1030
    assert result.prompt_tokens == 900
    assert result.completion_tokens == 130
    assert result.reasoning_tokens == 120
    assert "native trace" in caplog.text
    assert "tagged trace" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message",
    [
        {"content": "<think>unfinished trace"},
        {"content": "<think>completed trace</think>"},
        {"content": None, "reasoning_content": "native trace"},
        {"content": "", "reasoning": "native trace"},
        {"content": "  "},
    ],
)
async def test_reasoning_only_falls_back_once_with_own_budget(
    llm_config, http_stub, message, caplog
):
    llm_config.llm_providers["test"].max_retries = 3
    llm_config.llm_providers["test"].reasoning_effort = "low"
    llm_config.llm_providers["fallback"] = LLMProvider(
        name="fallback",
        type="openai_compatible",
        base_url="http://fallback/v1",
        api_key="not-needed",
        model="fast-model",
        max_tokens=8192,
    )
    llm_config.default_provider_priority = ["test", "fallback"]
    first = chat_response(**message)
    first["choices"][0]["finish_reason"] = "length"
    session = http_stub(first, chat_response("Fallback answer"))
    manager = LLMManager(llm_config)
    caplog.set_level("INFO", logger="kryten_llm.components.llm_manager")
    with patch("aiohttp.ClientSession", return_value=session):
        result = await manager.generate_response(LLMRequest("System", "User"))
    assert result.provider_used == "fallback"
    assert result.content == "Fallback answer"
    assert session.post.call_count == 2
    first_payload, second_payload = [call.kwargs["json"] for call in session.post.call_args_list]
    assert first_payload["max_tokens"] == 256
    assert first_payload["reasoning_effort"] == "low"
    assert second_payload["max_tokens"] == 8192
    assert "reasoning_effort" not in second_payload
    assert "finish_reason=length" in caplog.text
    assert "reasoning_tokens=120" in caplog.text


@pytest.mark.asyncio
async def test_responses_reasoning_only_preserves_diagnostics(llm_config, http_stub, caplog):
    provider = llm_config.llm_providers["test"]
    provider.api_mode = "responses"
    data = responses_response()
    data["output"] = data["output"][:1]
    data["status"] = "incomplete"
    data["incomplete_details"] = {"reason": "max_output_tokens"}
    session = http_stub(data)
    manager = LLMManager(llm_config)
    caplog.set_level("INFO", logger="kryten_llm.components.llm_manager")
    with patch("aiohttp.ClientSession", return_value=session):
        with pytest.raises(EmptyCompletionError, match="finish_reason=max_output_tokens"):
            await manager._call_openai_provider(provider, "test", LLMRequest("System", "User"))
    assert "native trace" in caplog.text
    assert "brief summary" in caplog.text
    assert session.post.call_count == 1


@pytest.mark.asyncio
async def test_all_reasoning_only_returns_failure(llm_config, http_stub):
    session = http_stub(chat_response("<think>no final answer"))
    with patch("aiohttp.ClientSession", return_value=session):
        result = await LLMManager(llm_config).generate_response(LLMRequest("System", "User"))
    assert result is None
    assert session.post.call_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("api_mode", ["chat_completions", "responses"])
@pytest.mark.parametrize("format_type", ["json_object", "json_schema"])
async def test_structured_output_on_both_endpoints(llm_config, http_stub, api_mode, format_type):
    llm_config.llm_providers["test"].api_mode = api_mode
    response_format = {"type": format_type}
    if format_type == "json_schema":
        response_format["json_schema"] = {
            "name": "assessment",
            "strict": True,
            "schema": {"type": "object", "properties": {}, "additionalProperties": False},
        }
    session = http_stub(responses_response() if api_mode == "responses" else chat_response())
    request = LLMRequest("System", "User", response_format=response_format)
    with patch("aiohttp.ClientSession", return_value=session):
        result = await LLMManager(llm_config).generate_response(request)
    assert result is not None
    payload = session.post.call_args.kwargs["json"]
    if api_mode == "responses":
        expected = {"type": format_type, **response_format.get("json_schema", {})}
        assert payload["text"] == {"format": expected}
        assert "response_format" not in payload
    else:
        assert payload["response_format"] == response_format
    assert (
        request.response_format == response_format
    )  # Conversion must not mutate a reused request.


@pytest.mark.asyncio
async def test_native_reasoning_aliases_are_logged_and_deduplicated(llm_config, http_stub, caplog):
    session = http_stub(chat_response(reasoning="trace", reasoning_content="trace"))
    caplog.set_level("INFO", logger="kryten_llm.components.llm_manager")
    with patch("aiohttp.ClientSession", return_value=session):
        result = await LLMManager(llm_config).generate_response(LLMRequest("System", "User"))
    assert result.content == "Public answer"
    traces = [
        record.message for record in caplog.records if "Model reasoning trace" in record.message
    ]
    assert len(traces) == 1
    assert traces[0].endswith("\ntrace")


def test_provider_accepts_long_generation_limits_and_validates_controls(llm_config):
    provider = llm_config.llm_providers["test"].model_dump()
    configured = LLMProvider.model_validate(
        {
            **provider,
            "max_tokens": 32768,
            "timeout_seconds": 600,
            "temperature": None,
            "reasoning_effort": "low",
            "api_mode": "responses",
        }
    )
    assert configured.max_tokens == 32768
    assert configured.timeout_seconds == 600
    for invalid in (
        {"api_mode": "unknown"},
        {"reasoning_effort": "tiny"},
        {"max_tokens": 0},
        {"timeout_seconds": 0},
        {"token_limit_parameter": "max_new_tokens"},
    ):
        with pytest.raises(ValidationError):
            LLMProvider.model_validate({**provider, **invalid})


@pytest.mark.asyncio
@pytest.mark.parametrize("api_mode", ["chat_completions", "responses"])
async def test_sampling_controls_and_outgoing_metadata(llm_config, http_stub, api_mode):
    provider = llm_config.llm_providers["test"]
    provider.api_mode = api_mode
    provider.top_p = 0.9
    provider.top_k = 40
    provider.min_p = 0.1
    provider.presence_penalty = 0.7
    provider.frequency_penalty = 0.8
    provider.repeat_penalty = 1.1
    provider.seed = 123
    request = LLMRequest(
        "Private system",
        "Private user",
        top_p=0.8,
        top_k=0,
        presence_penalty=0.0,
        frequency_penalty=-0.5,
        seed=0,
    )
    session = http_stub(responses_response() if api_mode == "responses" else chat_response())
    with patch("aiohttp.ClientSession", return_value=session):
        result = await LLMManager(llm_config).generate_response(request)
    payload = session.post.call_args.kwargs["json"]
    expected = dict(
        top_p=0.8,
        top_k=0,
        min_p=0.1,
        presence_penalty=0.0,
        frequency_penalty=-0.5,
        repeat_penalty=1.1,
        seed=0,
    )
    for key, value in expected.items():
        assert payload[key] == value
        assert result.request_parameters[key] == value
    assert result.request_parameters == {
        key: value for key, value in payload.items() if key not in ("messages", "input")
    }
    assert "Private" not in str(result.request_parameters)
    assert "Authorization" not in str(result.request_parameters)


@pytest.mark.asyncio
async def test_sampling_fallback_resolves_successful_provider(llm_config, http_stub):
    llm_config.llm_providers["test"].top_p = 0.7
    llm_config.llm_providers["test"].repeat_penalty = 1.2
    llm_config.llm_providers["fallback"] = LLMProvider(
        name="fallback",
        type="openai_compatible",
        base_url="http://fallback/v1",
        api_key="not-needed",
        model="fast-model",
        top_p=0.9,
        top_k=30,
    )
    llm_config.default_provider_priority = ["test", "fallback"]
    session = http_stub(chat_response("<think>unfinished"), chat_response())
    with patch("aiohttp.ClientSession", return_value=session):
        result = await LLMManager(llm_config).generate_response(LLMRequest("System", "User"))
    first, second = [call.kwargs["json"] for call in session.post.call_args_list]
    assert first["top_p"] == 0.7
    assert second["top_p"] == 0.9
    assert second["top_k"] == 30
    assert "repeat_penalty" not in second
    assert result.request_parameters["top_p"] == 0.9
    assert "repeat_penalty" not in result.request_parameters


@pytest.mark.parametrize(
    "invalid",
    [
        {"top_p": -0.1},
        {"top_p": 1.1},
        {"top_k": -1},
        {"min_p": 1.1},
        {"presence_penalty": 2.1},
        {"frequency_penalty": -2.1},
        {"repeat_penalty": 0},
    ],
)
def test_sampling_config_rejects_invalid_values(llm_config, invalid):
    with pytest.raises(ValidationError):
        LLMProvider.model_validate({**llm_config.llm_providers["test"].model_dump(), **invalid})


@pytest.mark.asyncio
@pytest.mark.parametrize("success", [False, True])
async def test_chat_service_leaves_sampling_to_selected_provider(llm_config, success):
    """The production chat path must not copy the default provider's small budget."""
    from kryten_llm.service import LLMService

    service = object.__new__(LLMService)
    service.config = llm_config
    llm_config.self_service.enabled = False
    service.health_monitor = None
    service._live_facets = None
    service._library_checkout = None
    service._facet_runtime = None
    service._context_pipeline = None
    service.start_time = 0
    service.command_handler = None
    service._handle_error = Mock(side_effect=AssertionError("Unexpected chat processing error"))
    service.deduplication_manager = Mock()
    for name in (
        "is_duplicate_chat_message",
        "should_ignore_historical_message",
        "should_ignore_old_message",
    ):
        getattr(service.deduplication_manager, name).return_value = False
    service.context_manager = Mock()
    service.context_manager.get_context.return_value = {}
    service.listener = SimpleNamespace(
        filter_message=AsyncMock(
            return_value={
                "username": "Viewer",
                "msg": "Hello",
                "time": 123,
                "meta": {"rank": 1},
            }
        )
    )
    service.trigger_engine = SimpleNamespace(
        check_triggers=AsyncMock(
            return_value=SimpleNamespace(
                trigger_type="mention",
                trigger_name="test",
                context="",
                priority=5,
                cleaned_message="Hello",
                preferred_provider="reasoning",
            )
        )
    )
    service.spam_detector = Mock()
    service.spam_detector.check_spam.return_value = SimpleNamespace(is_spam=False)
    service.rate_limiter = SimpleNamespace(
        check_rate_limit=AsyncMock(return_value=SimpleNamespace(allowed=True))
    )
    service.prompt_builder = Mock()
    service.prompt_builder.build_system_prompt.return_value = "System"
    service.prompt_builder.build_user_prompt.return_value = "User"
    service.llm_manager = SimpleNamespace(generate_response=AsyncMock(return_value=None))
    if success:
        service.command_handler = Mock()
        service.validator = Mock()
        service.validator.validate.return_value = SimpleNamespace(
            valid=False, reason="End test after context recording", severity="INFO"
        )
        service.llm_manager.generate_response.return_value = LLMResponse(
            content="Reply",
            provider_used="test",
            model_used="test-model",
            request_parameters={"temperature": 0.3, "max_tokens": 1024, "top_p": 0.9},
        )
    service.response_logger = SimpleNamespace(log_response=AsyncMock())
    await service._handle_chat_message(
        SimpleNamespace(
            username="Viewer",
            message="Hello",
            timestamp=datetime.now(timezone.utc),
            rank=1,
            channel="testroom",
            domain="cytu.be",
        )
    )
    service.llm_manager.generate_response.assert_awaited_once()
    request = service.llm_manager.generate_response.call_args.args[0]
    assert request.preferred_provider == "reasoning"
    assert request.temperature is None
    assert request.max_tokens is None
    assert request.reasoning_effort is None
    service._handle_error.assert_not_called()
    if success:
        metadata = service.command_handler.log_context.call_args.kwargs["metadata"]
        assert metadata["request"]["temperature"] == 0.3
        assert metadata["request"]["max_tokens"] == 1024
        assert metadata["request"]["top_p"] == 0.9
        assert metadata["request"]["provider"] == "test"
        assert metadata["request"]["settings_source"] == "outgoing_payload"
        assert metadata["request_overrides"]["temperature"] is None
