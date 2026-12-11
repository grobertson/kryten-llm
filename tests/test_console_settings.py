import copy
import hashlib
import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from kryten_llm.components.command_handler import (
    SETTINGS_SECRET_MARKER,
    CommandHandler,
)
from kryten_llm.components.config_reloader import ConfigReloader
from kryten_llm.models.config import LLMConfig


class NoPublishClient:
    def publish(self, *_args, **_kwargs):
        raise RuntimeError("No event loop in synchronous tests")


@pytest.fixture
def settings_handler(llm_config):
    current = llm_config
    applied = []

    async def apply(config):
        nonlocal current
        applied.append(config)
        current = config

    handler = CommandHandler(
        client=NoPublishClient(),
        get_config=lambda: current,
        apply_config=apply,
    )
    return handler, applied, lambda: current


def resolve(coroutine):
    try:
        coroutine.send(None)
    except StopIteration as result:
        return result.value
    raise AssertionError("The settings command unexpectedly suspended")


def command(handler, name, **payload):
    return resolve(
        handler._handle_command({"service": "llm", "command": name, **payload})
    )


def test_settings_snapshot_redacts_provider_secret(settings_handler):
    handler, _, _ = settings_handler

    response = command(handler, "settings.get")

    assert response["success"] is True
    snapshot = response["data"]
    assert (
        snapshot["settings"]["llm_providers"]["test"]["api_key"]
        == SETTINGS_SECRET_MARKER
    )
    assert "test-key" not in json.dumps(snapshot["settings"])
    assert "personality" in snapshot["editable_sections"]
    assert "nats" in snapshot["read_only_reasons"]
    assert snapshot["locked_paths"] == ["context.providers"]


def test_settings_preview_and_update_preserve_secrets(settings_handler):
    handler, applied, get_current = settings_handler
    original = command(handler, "settings.get")["data"]
    personality = {
        **original["settings"]["personality"],
        "response_style": "measured and warm",
    }
    updates = {"personality": personality}

    preview = command(
        handler,
        "settings.preview",
        expected_fingerprint=original["fingerprint"],
        updates=updates,
    )
    assert preview["success"] is True
    assert preview["data"]["applied"] is False
    assert "personality.response_style" in preview["data"]["changed_paths"]
    assert applied == []
    assert get_current().personality.response_style == "short and punchy"

    updated = command(
        handler,
        "settings.update",
        expected_fingerprint=original["fingerprint"],
        updates=updates,
    )
    assert updated["success"] is True
    assert updated["data"]["applied"] is True
    assert get_current().personality.response_style == "measured and warm"
    assert get_current().llm_providers["test"].api_key == "test-key"


def test_settings_updates_are_fingerprinted_and_validated(settings_handler):
    handler, _, _ = settings_handler
    snapshot = command(handler, "settings.get")["data"]
    updates = {
        "personality": {
            **snapshot["settings"]["personality"],
            "max_message_chars": 5000,
        }
    }

    invalid = command(
        handler,
        "settings.preview",
        expected_fingerprint=snapshot["fingerprint"],
        updates=updates,
    )
    assert invalid["success"] is False
    assert invalid["code"] == "invalid_request"

    stale = command(
        handler,
        "settings.preview",
        expected_fingerprint="0" * 64,
        updates={"personality": snapshot["settings"]["personality"]},
    )
    assert stale["success"] is False
    assert stale["code"] == "conflict"


def test_settings_reject_restart_only_changes(settings_handler):
    handler, _, get_current = settings_handler
    snapshot = command(handler, "settings.get")["data"]

    nats = command(
        handler,
        "settings.preview",
        expected_fingerprint=snapshot["fingerprint"],
        updates={"nats": {"servers": ["nats://elsewhere:4222"]}},
    )
    assert nats["success"] is False
    assert nats["code"] == "invalid_request"

    context = dict(snapshot["settings"]["context"])
    context["providers"] = [{"type": "video", "enabled": False}]
    locked = command(
        handler,
        "settings.preview",
        expected_fingerprint=snapshot["fingerprint"],
        updates={"context": context},
    )
    assert locked["success"] is False
    assert locked["code"] == "invalid_request"
    assert get_current().context.providers is None


def test_prompt_detail_preserves_generation_metadata(settings_handler):
    handler, _, _ = settings_handler
    handler.log_context(
        correlation_id="fixture-correlation",
        username="fixture-user",
        trigger_message="fixture message",
        trigger_type="mention",
        system_prompt="system",
        user_prompt="user",
        context_data={"recent_messages": []},
        response="reply",
        provider="local",
        model="fixture-model",
        metadata={
            "routing": {"tier": "premium"},
            "request": {"temperature": 0.4},
        },
    )

    result = command(
        handler,
        "context.get",
        correlation_id="fixture-correlation",
    )
    assert result["success"] is True
    assert result["data"]["metadata"]["routing"]["tier"] == "premium"
    assert result["data"]["metadata"]["request"]["temperature"] == 0.4


def test_settings_apply_reasoning_controls(settings_handler):
    handler, applied, get_current = settings_handler
    snapshot = command(handler, "settings.get")["data"]
    providers = snapshot["settings"]["llm_providers"]
    providers["test"].update(
        api_mode="responses", reasoning_effort="low", temperature=None,
        max_tokens=16384, timeout_seconds=300, top_p=0.9, top_k=40, min_p=0.05,
        presence_penalty=0.0, frequency_penalty=-0.5, repeat_penalty=1.1, seed=0,
    )
    result = command(
        handler, "settings.update", expected_fingerprint=snapshot["fingerprint"],
        updates={"llm_providers": providers},
    )
    assert result["success"] is True
    provider = get_current().llm_providers["test"]
    assert provider.api_mode == "responses"
    assert provider.reasoning_effort == "low"
    assert provider.temperature is None
    assert provider.max_tokens == 16384
    assert provider.timeout_seconds == 300
    assert provider.top_p == 0.9
    assert provider.top_k == 40
    assert provider.min_p == 0.05
    assert provider.presence_penalty == 0.0
    assert provider.frequency_penalty == -0.5
    assert provider.repeat_penalty == 1.1
    assert provider.seed == 0
    assert len(applied) == 1


def test_service_hot_reload_preserves_active_runtime_state(monkeypatch, llm_config):
    from kryten_llm import service as service_module

    class ReloadTracker:
        def __init__(self):
            self.applied = None

        def reload_config(self, config):
            self.applied = config

    rate_limiter = ReloadTracker()
    spam_detector = ReloadTracker()
    deduplication = ReloadTracker()
    current = llm_config
    updated = current.model_copy(deep=True)
    updated.testing.dry_run = True

    service = service_module.LLMService.__new__(service_module.LLMService)
    service.config = current
    service.rate_limiter = rate_limiter
    service.spam_detector = spam_detector
    service.deduplication_manager = deduplication
    service.context_manager = SimpleNamespace(config=current)
    service._context_pipeline = None

    monkeypatch.setattr(service_module, "MessageListener", lambda config: SimpleNamespace())
    monkeypatch.setattr(
        service_module,
        "TriggerEngine",
        lambda config: SimpleNamespace(triggers=list(config.triggers)),
    )
    monkeypatch.setattr(service_module, "PromptBuilder", lambda config: SimpleNamespace())
    monkeypatch.setattr(service_module, "ResponseFormatter", lambda config: SimpleNamespace())
    monkeypatch.setattr(service_module, "ResponseLogger", lambda config: SimpleNamespace())
    monkeypatch.setattr(service_module, "ResponseValidator", lambda config: SimpleNamespace())
    monkeypatch.setattr(
        service_module, "LLMManager", lambda config: SimpleNamespace(providers=config.llm_providers)
    )

    resolve(service.reload_config(updated))

    assert service.rate_limiter is rate_limiter
    assert service.spam_detector is spam_detector
    assert service.deduplication_manager is deduplication
    assert rate_limiter.applied is updated
    assert spam_detector.applied is updated.spam_detection
    assert deduplication.applied is updated.context


def test_source_settings_preview_and_save_include_restart_only_sections(llm_config):
    source = {
        "settings": BaseModel.model_dump(llm_config, mode="json"),
        "fingerprint": "",
        "path": "fixture/config.json",
    }
    source["settings"]["llm_providers"]["test"]["api_key"] = "${FIXTURE_KEY}"
    source["settings"]["personality"]["_comment"] = "preserve me"

    def fingerprint():
        encoded = json.dumps(
            source["settings"],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
        source["fingerprint"] = hashlib.sha256(encoded).hexdigest()
        return source["fingerprint"]

    applied = []
    persisted = []

    async def apply(config):
        applied.append(config)

    async def save(config, expected):
        assert expected == source["fingerprint"]
        persisted.append(config)
        source["settings"]["nats"] = BaseModel.model_dump(config, mode="json")["nats"]
        fingerprint()
        return {
            "success": True,
            "fingerprint": source["fingerprint"],
            "path": source["path"],
        }

    fingerprint()
    handler = CommandHandler(
        client=NoPublishClient(),
        get_config=lambda: llm_config,
        apply_config=apply,
        get_source_config=lambda: copy.deepcopy(source),
        save_source_config=save,
    )
    updates = {"nats": {"servers": ["nats://replacement:4222"]}}

    snapshot = command(handler, "settings.get")["data"]
    assert snapshot["source_settings"]["llm_providers"]["test"]["api_key"] == SETTINGS_SECRET_MARKER
    preview = command(
        handler,
        "settings.source.preview",
        expected_fingerprint=source["fingerprint"],
        updates=updates,
    )
    assert preview["success"] is True
    assert preview["data"]["restart_required"] is True
    assert preview["data"]["persisted"] is False

    saved = command(
        handler,
        "settings.source.save",
        expected_fingerprint=source["fingerprint"],
        updates=updates,
    )
    assert saved["success"] is True
    assert saved["data"]["persisted"] is True
    assert saved["data"]["restart_required"] is True
    assert saved["data"]["applied"] is False
    assert len(persisted) == 1
    assert applied == []


def test_source_config_save_preserves_comments_and_secret_references(tmp_path, llm_config):
    source = BaseModel.model_dump(llm_config, mode="json")
    source["llm_providers"]["test"]["api_key"] = "${FIXTURE_KEY}"
    source["personality"]["_comment"] = "Preserve this source note."
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(source), encoding="utf-8")
    current = LLMConfig.model_validate(source)
    reloader = ConfigReloader(config_path, current_config=current)
    snapshot = reloader.source_snapshot()

    candidate = current.model_copy(deep=True)
    candidate.personality.response_style = "calm and precise"
    candidate.nats.servers = ["nats://replacement:4222"]
    saved = resolve(reloader.save_config(candidate, snapshot["fingerprint"]))

    assert saved["success"] is True
    persisted = json.loads(config_path.read_text(encoding="utf-8"))
    assert persisted["personality"]["_comment"] == "Preserve this source note."
    assert persisted["personality"]["response_style"] == "calm and precise"
    assert persisted["llm_providers"]["test"]["api_key"] == "${FIXTURE_KEY}"
    assert persisted["nats"]["servers"] == ["nats://replacement:4222"]

    stale = resolve(reloader.save_config(candidate, snapshot["fingerprint"]))
    assert stale == {
        "success": False,
        "code": "conflict",
        "error": "The source config changed. Refresh before saving.",
    }
