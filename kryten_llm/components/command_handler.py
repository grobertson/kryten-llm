"""Command handler for kryten-llm service.

Handles request/reply commands on kryten.llm.command subject.
Provides system.ping, context logging, and other service management commands.
"""

import copy
import hashlib
import hmac
import json
import logging
import re
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from kryten import KrytenClient
from pydantic import BaseModel

if TYPE_CHECKING:
    from kryten_llm.models.config import LLMConfig


SETTINGS_SECRET_MARKER = "__KRYTEN_CONFIGURED_SECRET__"
EDITABLE_SETTINGS_SECTIONS = (
    "templates",
    "personality",
    "llm_providers",
    "default_provider",
    "default_provider_priority",
    "retry_strategy",
    "auto_participation",
    "media_change",
    "triggers",
    "rate_limits",
    "message_processing",
    "testing",
    "context",
    "formatting",
    "validation",
    "spam_detection",
    "error_handling",
    "ignored_users",
    "routing",
    "memory_commands",
    "self_service",
)
READ_ONLY_SETTINGS_REASONS = {
    "media_tools": "MCP media tool configuration requires a service restart.",
    "conversation": "Conversation session policy requires a service restart.",
    "nats": "Connection settings require a service restart.",
    "channels": "Channel bindings require a service restart.",
    "live_facets": "The live personality binding requires a service restart.",
    "service": "Service identity requires a service restart.",
    "service_metadata": "Service identity and lifecycle settings require a service restart.",
    "metrics": "The metrics listener requires a service restart.",
    "retention": "The retention sweeper requires a service restart.",
    "confidence_drift": "The confidence drift sweeper requires a service restart.",
    "compaction": "The compaction sweeper requires a service restart.",
}
LOCKED_SETTING_PATHS = {"context.providers"}


class SettingsConflictError(ValueError):
    """The displayed settings changed before an update could be applied."""


class SettingsValidationError(ValueError):
    """A runtime settings document is invalid."""


def _secret_setting_name(name: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
    return (
        normalized
        in {
            "api_key",
            "authorization",
            "bearer_token",
            "client_secret",
            "cookie",
            "credentials",
            "dsn",
            "password",
            "secret",
            "token",
        }
        or normalized.endswith("_api_key")
        or normalized.endswith("_credentials")
        or normalized.endswith("_dsn")
        or normalized.endswith("_password")
        or normalized.endswith("_secret")
        or normalized.endswith("_token")
    )


def _redact_url_credentials(value: str) -> str:
    return re.sub(
        r"(?P<scheme>[a-z][a-z0-9+.-]*://)[^/@\s:]+:[^/@\s]+@",
        r"\g<scheme>***:***@",
        value,
        flags=re.IGNORECASE,
    )


def _redact_settings(value: Any, key: str | None = None) -> Any:
    if key and _secret_setting_name(key):
        return SETTINGS_SECRET_MARKER if value not in (None, "") else value
    if isinstance(value, dict):
        return {name: _redact_settings(item, str(name)) for name, item in value.items()}
    if isinstance(value, list):
        return [_redact_settings(item) for item in value]
    if isinstance(value, str):
        return _redact_url_credentials(value)
    return value


def _restore_settings_secrets(updated: Any, original: Any) -> Any:
    if updated == SETTINGS_SECRET_MARKER:
        return copy.deepcopy(original)
    if isinstance(updated, dict):
        original_dict = original if isinstance(original, dict) else {}
        return {
            name: _restore_settings_secrets(item, original_dict.get(name))
            for name, item in updated.items()
        }
    if isinstance(updated, list):
        original_list = original if isinstance(original, list) else []
        return [
            _restore_settings_secrets(
                item, original_list[index] if index < len(original_list) else None
            )
            for index, item in enumerate(updated)
        ]
    return updated


def _changed_paths(before: Any, after: Any, path: str = "") -> list[str]:
    if before == after:
        return []
    if isinstance(before, dict) and isinstance(after, dict):
        paths: list[str] = []
        for name in sorted(before.keys() | after.keys()):
            child = f"{path}.{name}" if path else str(name)
            paths.extend(_changed_paths(before.get(name), after.get(name), child))
        return paths
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        paths = []
        for index, (old, new) in enumerate(zip(before, after, strict=True)):
            paths.extend(_changed_paths(old, new, f"{path}.{index}"))
        return paths
    return [path or "$"]


@dataclass
class ContextLogEntry:
    """A logged context entry for an LLM request."""

    timestamp: datetime
    correlation_id: str | None
    username: str
    trigger_message: str
    trigger_type: str
    system_prompt: str
    user_prompt: str
    context_data: dict[str, Any]
    response: str | None = None
    provider: str | None = None
    model: str | None = None
    tokens_used: int = 0
    response_time: float = 0.0
    success: bool = True
    metadata: dict[str, Any] | None = None


class CommandHandler:
    """Handles commands on kryten.llm.command subject."""

    def __init__(
        self,
        client: KrytenClient,
        service_name: str = "llm",
        version: str = "unknown",
        start_time: float | None = None,
        max_log_entries: int = 100,
        metrics_port: int | None = None,
        get_config: "Callable[[], LLMConfig] | None" = None,
        apply_config: Callable[[Any], Awaitable[None]] | None = None,
        reload_config: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        get_source_config: Callable[[], dict[str, Any]] | None = None,
        save_source_config: Callable[[Any, str], Awaitable[dict[str, Any]]] | None = None,
        get_rate_limit_snapshot: Callable[[], dict[str, Any]] | None = None,
    ):
        """Initialize command handler.

        Args:
            client: KrytenClient instance
            service_name: Service name for responses
            version: Service version
            start_time: Service start timestamp
            max_log_entries: Maximum context log entries to keep
            metrics_port: HTTP port for metrics endpoint (if enabled)
            get_config: Callback to retrieve the current config object
            apply_config: Callback to atomically apply a new config object
            reload_config: Callback to reload config from disk/source
            get_source_config: Callback to read the complete redacted source snapshot
            save_source_config: Callback to atomically persist a validated config
            get_rate_limit_snapshot: Callback for live rate-limit counters
        """
        self.client = client
        self.service_name = service_name
        self.version = version
        self.start_time = start_time or time.time()
        self.metrics_port = metrics_port
        self.logger = logging.getLogger(__name__)

        # Context log - circular buffer of recent requests
        self._context_log: deque[ContextLogEntry] = deque(maxlen=max_log_entries)
        self.context_guard: Callable[[ContextLogEntry], Awaitable[bool]] | None = None
        self.forget_conversations: Callable[[], Awaitable[None]] | None = None

        # Subscribers for live context streaming
        self._log_subscribers: list[str] = []

        self._get_config: "Callable[[], LLMConfig] | None" = get_config
        self._apply_config_cb = apply_config
        self._reload_config_cb = reload_config
        self._get_source_config_cb = get_source_config
        self._save_source_config_cb = save_source_config
        self._get_rate_limit_snapshot = get_rate_limit_snapshot

        self._subscription = None

        # Sprint 10: memory provider reference for forget.user / inspect.user.
        # Injected after the pipeline is built (set_memory_provider).
        self._memory_provider: Any = None

    async def prune_context(self) -> None:
        if self.context_guard is None:
            return
        snapshot = tuple(self._context_log)
        checked = {id(entry) for entry in snapshot}
        retained = [entry for entry in snapshot if await self.context_guard(entry)]
        # Keep entries appended while asynchronous checks were running.
        retained.extend(entry for entry in tuple(self._context_log) if id(entry) not in checked)
        self._context_log = deque(retained, maxlen=self._context_log.maxlen)

    def set_memory_provider(self, provider: Any) -> None:
        """Inject the LongTermMemoryProvider so memory commands can reach it.

        Called from service.py after the context pipeline is built (Sprint 10).
        Safe to call with None to clear the reference.
        """
        self._memory_provider = provider

    async def start(self) -> None:
        """Subscribe to command subject."""
        subject = "kryten.llm.command"
        self._subscription = await self.client.subscribe_request_reply(
            subject, self._handle_command
        )
        self.logger.info(f"Command handler subscribed to {subject}")

    async def stop(self) -> None:
        """Unsubscribe from command subject."""
        if self._subscription:
            # KrytenClient manages subscription cleanup
            self._subscription = None
        self.logger.info("Command handler stopped")

    def set_reload_callback(
        self, reload_callback: Callable[[], Awaitable[dict[str, Any]]] | None
    ) -> None:
        """Update runtime reload callback (used when reloader is initialized later)."""
        self._reload_config_cb = reload_callback

    def set_source_config_callbacks(
        self,
        source_callback: Callable[[], dict[str, Any]] | None,
        save_callback: Callable[[Any, str], Awaitable[dict[str, Any]]] | None,
    ) -> None:
        """Wire complete source-document inspection and persistence."""
        self._get_source_config_cb = source_callback
        self._save_source_config_cb = save_callback

    def log_context(
        self,
        correlation_id: str | None,
        username: str,
        trigger_message: str,
        trigger_type: str,
        system_prompt: str,
        user_prompt: str,
        context_data: dict[str, Any],
        response: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        tokens_used: int = 0,
        response_time: float = 0.0,
        success: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Log a context entry for an LLM request.

        Args:
            correlation_id: Request correlation ID
            username: Username who triggered the request
            trigger_message: The message that triggered the request
            trigger_type: Type of trigger (mention, keyword, etc.)
            system_prompt: The system prompt sent to LLM
            user_prompt: The user prompt sent to LLM
            context_data: Context data (video, recent messages, etc.)
            response: LLM response (if available)
            provider: LLM provider used
            model: Model used
            tokens_used: Tokens consumed
            response_time: Response time in seconds
            success: Whether the request succeeded
        """
        entry = ContextLogEntry(
            timestamp=datetime.now(timezone.utc),
            correlation_id=correlation_id,
            username=username,
            trigger_message=trigger_message,
            trigger_type=trigger_type,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            context_data=context_data,
            response=response,
            provider=provider,
            model=model,
            tokens_used=tokens_used,
            response_time=response_time,
            success=success,
            metadata=metadata,
        )
        self._context_log.append(entry)

        # Publish to live stream subject (fire and forget)
        self._publish_log_entry(entry)

    def _publish_log_entry(self, entry: ContextLogEntry) -> None:
        """Publish a log entry to the live stream subject."""
        import asyncio

        try:
            # Convert entry to dict for publishing
            data = {
                "timestamp": entry.timestamp.isoformat(),
                "correlation_id": entry.correlation_id,
                "username": entry.username,
                "trigger_message": entry.trigger_message,
                "trigger_type": entry.trigger_type,
                "system_prompt_preview": (
                    entry.system_prompt[:200] + "..."
                    if len(entry.system_prompt) > 200
                    else entry.system_prompt
                ),
                "user_prompt_preview": (
                    entry.user_prompt[:500] + "..."
                    if len(entry.user_prompt) > 500
                    else entry.user_prompt
                ),
                "context_summary": {
                    "video_title": (
                        entry.context_data.get("current_video", {}).get("title")
                        if entry.context_data.get("current_video")
                        else None
                    ),
                    "message_count": len(entry.context_data.get("recent_messages", [])),
                },
                "response_preview": (
                    entry.response[:300] + "..."
                    if entry.response and len(entry.response) > 300
                    else entry.response
                ),
                "provider": entry.provider,
                "model": entry.model,
                "tokens_used": entry.tokens_used,
                "response_time": entry.response_time,
                "success": entry.success,
                "metadata": entry.metadata or {},
            }

            # Publish to stream subject (non-blocking)
            asyncio.create_task(self.client.publish("kryten.llm.context.log", data))
        except Exception as e:
            self.logger.debug(f"Failed to publish log entry: {e}")

    async def _handle_command(self, request: dict) -> dict:
        """Handle incoming command requests.

        Args:
            request: Command request dict

        Returns:
            Response dict
        """
        command = request.get("command", "")

        if not command:
            return {
                "service": self.service_name,
                "success": False,
                "error": "Missing 'command' field",
            }

        # Check service routing
        service = request.get("service")
        if service and service not in ("llm", "system"):
            return {
                "service": self.service_name,
                "success": False,
                "error": f"Command intended for '{service}', not '{self.service_name}'",
            }

        # Dispatch command
        handlers = {
            "system.ping": self._handle_ping,
            "system.health": self._handle_health,
            "system.reload": self._handle_system_reload,
            "settings.get": self._handle_settings_get,
            "settings.preview": self._handle_settings_preview,
            "settings.update": self._handle_settings_update,
            "settings.source.preview": self._handle_settings_source_preview,
            "settings.source.save": self._handle_settings_source_save,
            "context.recent": self._handle_context_recent,
            "context.get": self._handle_context_get,
            "personality.get": self._handle_personality_get,
            "personality.update": self._handle_personality_update,
            "triggers.list": self._handle_triggers_list,
            "triggers.update": self._handle_triggers_update,
            "triggers.toggle": self._handle_triggers_toggle,
            "rate_limits.get": self._handle_rate_limits_get,
            "rate_limits.update": self._handle_rate_limits_update,
            "providers.list": self._handle_providers_list,
            # Sprint 10: memory privacy commands (REQ-170, REQ-210)
            "forget.user": self._handle_forget_user,
            "inspect.user": self._handle_inspect_user,
        }

        handler = handlers.get(command)
        if not handler:
            return {
                "service": self.service_name,
                "command": command,
                "success": False,
                "error": f"Unknown command: {command}",
            }

        try:
            result = await handler(request)
            return {
                "service": self.service_name,
                "command": command,
                "success": True,
                "data": result,
            }
        except Exception as e:
            self.logger.error(f"Error handling command '{command}': {e}", exc_info=True)
            response = {
                "service": self.service_name,
                "command": command,
                "success": False,
                "error": str(e),
            }
            if isinstance(e, SettingsConflictError):
                response["code"] = "conflict"
            elif isinstance(e, SettingsValidationError):
                response["code"] = "invalid_request"
            return response

    async def _handle_ping(self, request: dict) -> dict:
        """Handle system.ping command.

        Returns:
            Ping response with service info
        """
        uptime = time.time() - self.start_time

        response = {
            "pong": True,
            "service": self.service_name,
            "version": self.version,
            "uptime_seconds": uptime,
            "timestamp": datetime.now().isoformat(),
        }

        # Include metrics endpoint if configured
        if self.metrics_port:
            response["metrics_endpoint"] = f"http://localhost:{self.metrics_port}/metrics"

        return response

    async def _handle_health(self, request: dict) -> dict:
        """Handle system.health command.

        Returns:
            Health status
        """
        uptime = time.time() - self.start_time

        return {
            "status": "healthy",
            "service": self.service_name,
            "version": self.version,
            "uptime_seconds": uptime,
            "context_log_size": len(self._context_log),
        }

    def _check_prompt_scope(self, request: dict) -> None:
        if "bot_id" not in request and "room_id" not in request:
            return
        live = self._require_config().live_facets
        if live is None or (request.get("bot_id"), request.get("room_id")) != (
            live.bot_id,
            live.room_id,
        ):
            raise ValueError("Prompt scope is unavailable")

    def _check_settings_scope(self, request: dict) -> None:
        live = self._require_config().live_facets
        if live is not None and (request.get("bot_id"), request.get("room_id")) != (
            live.bot_id,
            live.room_id,
        ):
            raise ValueError("Settings scope is unavailable")

    async def _handle_context_recent(self, request: dict) -> dict:
        """Handle context.recent command - get recent context log entries.

        Args:
            request: May contain 'limit' (default 10)

        Returns:
            Recent log entries
        """
        self._check_prompt_scope(request)
        await self.prune_context()
        limit = max(1, min(int(request.get("limit", 10)), 50))

        entries = []
        for entry in list(self._context_log)[-limit:]:
            entries.append(
                {
                    "timestamp": entry.timestamp.isoformat(),
                    "correlation_id": entry.correlation_id,
                    "username": entry.username,
                    "trigger_message": entry.trigger_message[:100],
                    "trigger_type": entry.trigger_type,
                    "response_preview": (entry.response[:100] if entry.response else None),
                    "provider": entry.provider,
                    "model": entry.model,
                    "tokens_used": entry.tokens_used,
                    "response_time": entry.response_time,
                    "success": entry.success,
                    "metadata": entry.metadata or {},
                }
            )

        return {
            "entries": entries,
            "total": len(self._context_log),
        }

    async def _handle_context_get(self, request: dict) -> dict:
        """Handle context.get command - get full details for a specific entry.

        Args:
            request: Must contain 'correlation_id' or 'index'

        Returns:
            Full context entry details
        """
        self._check_prompt_scope(request)
        await self.prune_context()
        correlation_id = request.get("correlation_id")
        index = request.get("index")

        entry = None

        if correlation_id:
            for e in self._context_log:
                if e.correlation_id == correlation_id:
                    entry = e
                    break
        elif index is not None:
            try:
                entries = list(self._context_log)
                if 0 <= index < len(entries):
                    entry = entries[index]
            except (IndexError, TypeError):
                pass

        if not entry:
            raise ValueError("Entry not found")

        return {
            "timestamp": entry.timestamp.isoformat(),
            "correlation_id": entry.correlation_id,
            "username": entry.username,
            "trigger_message": entry.trigger_message,
            "trigger_type": entry.trigger_type,
            "system_prompt": entry.system_prompt,
            "user_prompt": entry.user_prompt,
            "context_data": entry.context_data,
            "response": entry.response,
            "provider": entry.provider,
            "model": entry.model,
            "tokens_used": entry.tokens_used,
            "response_time": entry.response_time,
            "success": entry.success,
            "metadata": entry.metadata or {},
        }

    def _require_config(self) -> "LLMConfig":
        """Return current config or raise if command handler was not wired for config ops."""
        if not self._get_config:
            raise RuntimeError("Configuration access is not available")
        return self._get_config()

    @staticmethod
    def _raw_settings(config: "LLMConfig") -> dict[str, Any]:
        return BaseModel.model_dump(config, mode="json")

    @classmethod
    def _settings_fingerprint(cls, config: "LLMConfig") -> str:
        encoded = json.dumps(
            cls._raw_settings(config),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    def _settings_snapshot(self, config: "LLMConfig") -> dict[str, Any]:
        raw = self._raw_settings(config)
        snapshot = {
            "fingerprint": self._settings_fingerprint(config),
            "settings": _redact_settings(raw),
            "editable_sections": list(EDITABLE_SETTINGS_SECTIONS),
            "read_only_reasons": {
                name: READ_ONLY_SETTINGS_REASONS.get(
                    name,
                    "This section is not hot-reloadable; change the source config and restart the service.",
                )
                for name in raw
                if name not in EDITABLE_SETTINGS_SECTIONS
            },
            "locked_paths": sorted(LOCKED_SETTING_PATHS),
            "runtime_only": True,
            "service": {
                "name": self.service_name,
                "version": self.version,
                "uptime_seconds": time.time() - self.start_time,
                "context_log_size": len(self._context_log),
            },
        }
        if self._get_source_config_cb:
            try:
                source = self._get_source_config_cb()
                if (
                    not isinstance(source, dict)
                    or not isinstance(source.get("settings"), dict)
                    or not isinstance(source.get("fingerprint"), str)
                ):
                    raise RuntimeError("Invalid source configuration snapshot")
                snapshot.update(
                    {
                        "source_settings": _redact_settings(source["settings"]),
                        "source_fingerprint": source["fingerprint"],
                        "source_path": str(source.get("path") or ""),
                        "source_available": True,
                    }
                )
            except Exception as error:
                self.logger.error("Failed to read source configuration: %s", error)
                snapshot.update(
                    {
                        "source_available": False,
                        "source_error": f"Source config unavailable: {error}",
                    }
                )
        else:
            snapshot.update({"source_available": False})
        return snapshot

    def _validated_settings_candidate(self, request: dict) -> tuple["LLMConfig", dict[str, Any]]:
        current = self._require_config()
        expected = request.get("expected_fingerprint")
        if not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
            raise SettingsValidationError("A settings fingerprint is required")
        if not hmac.compare_digest(expected, self._settings_fingerprint(current)):
            raise SettingsConflictError(
                "Settings changed in the service. Refresh before applying this draft."
            )
        updates = request.get("updates")
        if not isinstance(updates, dict) or not updates:
            raise SettingsValidationError("Provide at least one settings section")

        document = copy.deepcopy(self._raw_settings(current))
        before = copy.deepcopy(document)
        for section, value in updates.items():
            if section not in EDITABLE_SETTINGS_SECTIONS:
                reason = READ_ONLY_SETTINGS_REASONS.get(
                    section, f"{section} is not a hot-reloadable settings section."
                )
                raise SettingsValidationError(reason)
            document[section] = copy.deepcopy(value)

        restored = _restore_settings_secrets(document, before)
        if isinstance(restored.get("context"), dict):
            proposed_providers = restored["context"].get("providers")
            current_providers = before.get("context", {}).get("providers")
            if proposed_providers != current_providers:
                raise SettingsValidationError(
                    "context.providers is restart-only. Use the source config for pipeline changes."
                )
            restored["context"]["providers"] = copy.deepcopy(current_providers)

        try:
            candidate = type(current).model_validate(restored)
        except Exception as error:
            details = getattr(error, "errors", lambda **_kwargs: [])(
                include_url=False, include_input=False
            )
            summary = "; ".join(
                f"{'.'.join(str(part) for part in item.get('loc', ()))}: "
                f"{item.get('msg', 'invalid value')}"
                for item in details[:8]
            )
            raise SettingsValidationError(
                f"Settings validation failed: {summary or type(error).__name__}"
            ) from None
        valid, errors = candidate.validate_config()
        if not valid:
            raise SettingsValidationError("Settings validation failed: " + "; ".join(errors))
        changed = _changed_paths(before, self._raw_settings(candidate))
        if not changed:
            raise SettingsValidationError("The settings draft does not change the service")
        return candidate, {"changed_paths": changed}

    def _validated_source_candidate(self, request: dict) -> tuple["LLMConfig", dict[str, Any], str]:
        if not self._get_source_config_cb:
            raise RuntimeError("Source configuration inspection is not enabled")
        source = self._get_source_config_cb()
        source_document = source.get("settings")
        source_fingerprint = source.get("fingerprint")
        if not isinstance(source_document, dict) or not isinstance(source_fingerprint, str):
            raise RuntimeError("Invalid source configuration snapshot")
        expected = request.get("expected_fingerprint")
        if not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
            raise SettingsValidationError("A source settings fingerprint is required")
        if not hmac.compare_digest(expected, source_fingerprint):
            raise SettingsConflictError(
                "The source config changed on disk. Refresh before saving this draft."
            )
        updates = request.get("updates")
        if not isinstance(updates, dict) or not updates:
            raise SettingsValidationError("Provide at least one source settings section")

        current = self._require_config()
        document = copy.deepcopy(source_document)
        model_fields = type(current).model_fields
        for section, value in updates.items():
            if section not in model_fields:
                raise SettingsValidationError(f"{section} is not a supported config section")
            document[section] = copy.deepcopy(value)
        restored = _restore_settings_secrets(document, source_document)
        try:
            source_model = type(current).model_validate(source_document)
            candidate = type(current).model_validate(restored)
        except Exception as error:
            details = getattr(error, "errors", lambda **_kwargs: [])(
                include_url=False, include_input=False
            )
            summary = "; ".join(
                f"{'.'.join(str(part) for part in item.get('loc', ()))}: "
                f"{item.get('msg', 'invalid value')}"
                for item in details[:8]
            )
            raise SettingsValidationError(
                f"Source settings validation failed: {summary or type(error).__name__}"
            ) from None
        valid, errors = candidate.validate_config()
        if not valid:
            raise SettingsValidationError("Source settings validation failed: " + "; ".join(errors))
        changed = _changed_paths(
            self._raw_settings(source_model),
            self._raw_settings(candidate),
        )
        if not changed:
            raise SettingsValidationError("The source settings draft does not change the file")
        runtime_before = self._raw_settings(self._require_config())
        runtime_after = self._raw_settings(candidate)
        runtime_changes = _changed_paths(runtime_before, runtime_after)
        restart_required = any(
            path.split(".", 1)[0] not in EDITABLE_SETTINGS_SECTIONS
            or path == "context.providers"
            or path.startswith("context.providers.")
            or (current.live_facets is not None and path == "personality.character_name")
            for path in runtime_changes
        )
        return (
            candidate,
            {
                "changed_paths": changed,
                "restart_required": restart_required,
            },
            source_fingerprint,
        )

    async def _apply_config(self, new_config: Any) -> None:
        """Apply a full config object through the service callback."""
        if not self._apply_config_cb:
            raise RuntimeError("Configuration updates are not enabled")
        await self._apply_config_cb(new_config)

    async def _save_source_config(self, new_config: Any, expected_fingerprint: str) -> dict:
        """Atomically persist a source config candidate."""
        if not self._save_source_config_cb:
            raise RuntimeError("Source configuration saves are not enabled")
        return await self._save_source_config_cb(new_config, expected_fingerprint)

    async def _handle_system_reload(self, request: dict) -> dict:
        """Handle system.reload by invoking configured reload callback."""
        if not self._reload_config_cb:
            raise RuntimeError("Hot reload is not configured for this service")
        return await self._reload_config_cb()

    async def _handle_settings_get(self, request: dict) -> dict:
        """Return the complete redacted runtime configuration."""
        self._check_settings_scope(request)
        return self._settings_snapshot(self._require_config())

    async def _handle_settings_preview(self, request: dict) -> dict:
        """Validate a settings draft without applying it."""
        self._check_settings_scope(request)
        candidate, result = self._validated_settings_candidate(request)
        return {**self._settings_snapshot(candidate), **result, "applied": False}

    async def _handle_settings_update(self, request: dict) -> dict:
        """Validate and atomically apply a settings draft."""
        self._check_settings_scope(request)
        candidate, result = self._validated_settings_candidate(request)
        await self._apply_config(candidate)
        self.logger.info(
            "audit: runtime settings applied for bot=%s room=%s paths=%s",
            request.get("bot_id"),
            request.get("room_id"),
            ",".join(result["changed_paths"]),
        )
        return {**self._settings_snapshot(candidate), **result, "applied": True}

    async def _handle_settings_source_preview(self, request: dict) -> dict:
        """Validate a complete source config draft without writing the file."""
        self._check_settings_scope(request)
        candidate, result, _fingerprint = self._validated_source_candidate(request)
        return {
            **self._settings_snapshot(self._require_config()),
            **result,
            "candidate_settings": _redact_settings(self._raw_settings(candidate)),
            "applied": False,
            "persisted": False,
        }

    async def _handle_settings_source_save(self, request: dict) -> dict:
        """Validate and atomically save a complete source config draft."""
        self._check_settings_scope(request)
        candidate, result, fingerprint = self._validated_source_candidate(request)
        saved = await self._save_source_config(candidate, fingerprint)
        if saved.get("success") is not True:
            if saved.get("code") == "conflict":
                raise SettingsConflictError(str(saved.get("error") or "The source config changed"))
            raise RuntimeError(str(saved.get("error") or "Source config save failed"))

        applied = False
        if not result["restart_required"]:
            await self._apply_config(candidate)
            applied = True
        displayed = candidate if applied else self._require_config()
        self.logger.info(
            "audit: source settings saved for bot=%s room=%s paths=%s applied=%s restart=%s",
            request.get("bot_id"),
            request.get("room_id"),
            ",".join(result["changed_paths"]),
            applied,
            result["restart_required"],
        )
        return {
            **self._settings_snapshot(displayed),
            **result,
            "applied": applied,
            "persisted": True,
            "source_save": saved,
        }

    async def _handle_personality_get(self, request: dict) -> dict:
        """Handle personality.get command."""
        config = self._require_config()
        return config.personality.model_dump()

    async def _handle_personality_update(self, request: dict) -> dict:
        """Handle personality.update command."""
        config = self._require_config()
        allowed_fields = {
            "character_name",
            "character_description",
            "personality_traits",
            "expertise",
            "response_style",
            "name_variations",
            "rules",
            "max_message_chars",
        }
        updates = {k: v for k, v in request.items() if k in allowed_fields}
        if not updates:
            raise ValueError("No personality fields provided to update")

        document = self._raw_settings(config)
        document["personality"].update(updates)
        try:
            new_config = type(config).model_validate(document)
        except Exception as error:
            raise SettingsValidationError(
                f"Personality settings validation failed: {type(error).__name__}"
            ) from None

        await self._apply_config(new_config)
        return new_config.personality.model_dump()

    async def _handle_triggers_list(self, request: dict) -> dict:
        """Handle triggers.list command."""
        config = self._require_config()
        return {"triggers": [trigger.model_dump() for trigger in config.triggers]}

    async def _handle_triggers_update(self, request: dict) -> dict:
        """Handle triggers.update command."""
        config = self._require_config()
        trigger_name = request.get("name")
        if not trigger_name:
            raise ValueError("Missing required field: name")

        allowed_fields = {
            "patterns",
            "probability",
            "cooldown_seconds",
            "context",
            "response_style",
            "max_responses_per_hour",
            "priority",
            "enabled",
            "llm_provider",
            "preferred_provider",
            "preferred_tier",
        }
        updates = {k: v for k, v in request.items() if k in allowed_fields}
        if not updates:
            raise ValueError("No trigger fields provided to update")

        document = self._raw_settings(config)
        target_index = next(
            (
                index
                for index, trigger in enumerate(document.get("triggers", []))
                if trigger.get("name") == trigger_name
            ),
            None,
        )
        target_trigger = document["triggers"][target_index] if target_index is not None else None

        if target_trigger is None:
            raise ValueError(f"Trigger not found: {trigger_name}")

        target_trigger.update(updates)
        new_config = type(config).model_validate(document)

        await self._apply_config(new_config)
        return new_config.triggers[target_index].model_dump()

    async def _handle_triggers_toggle(self, request: dict) -> dict:
        """Handle triggers.toggle command."""
        config = self._require_config()
        trigger_name = request.get("name")
        if not trigger_name:
            raise ValueError("Missing required field: name")

        document = self._raw_settings(config)
        target_index = next(
            (
                index
                for index, trigger in enumerate(document.get("triggers", []))
                if trigger.get("name") == trigger_name
            ),
            None,
        )
        target_trigger = document["triggers"][target_index] if target_index is not None else None

        if target_trigger is None:
            raise ValueError(f"Trigger not found: {trigger_name}")

        target_trigger["enabled"] = not target_trigger["enabled"]
        new_config = type(config).model_validate(document)
        await self._apply_config(new_config)

        return {
            "name": target_trigger["name"],
            "enabled": target_trigger["enabled"],
        }

    async def _handle_rate_limits_get(self, request: dict) -> dict:
        """Handle rate_limits.get command."""
        config = self._require_config()
        payload = {
            "config": config.rate_limits.model_dump(),
        }
        if self._get_rate_limit_snapshot:
            payload["live"] = self._get_rate_limit_snapshot()
        return payload

    async def _handle_rate_limits_update(self, request: dict) -> dict:
        """Handle rate_limits.update command."""
        config = self._require_config()
        allowed_fields = set(config.rate_limits.model_fields.keys())
        updates = {k: v for k, v in request.items() if k in allowed_fields}
        if not updates:
            raise ValueError("No rate limit fields provided to update")

        document = self._raw_settings(config)
        document["rate_limits"].update(updates)
        new_config = type(config).model_validate(document)

        await self._apply_config(new_config)
        return new_config.rate_limits.model_dump()

    async def _handle_providers_list(self, request: dict) -> dict:
        """Handle providers.list command."""
        config = self._require_config()
        providers = []
        for name, provider in config.llm_providers.items():
            api_key = provider.api_key or ""
            masked_key = "" if not api_key else f"{api_key[:4]}..."
            providers.append(
                {
                    "name": name,
                    "type": provider.type,
                    "base_url": provider.base_url,
                    "model": provider.model,
                    "api_mode": provider.api_mode,
                    "reasoning_effort": provider.reasoning_effort,
                    "token_limit_parameter": provider.token_limit_parameter,
                    "priority": provider.priority,
                    "max_tokens": provider.max_tokens,
                    "temperature": provider.temperature,
                    **{
                        key: getattr(provider, key)
                        for key in (
                            "top_p",
                            "top_k",
                            "min_p",
                            "presence_penalty",
                            "frequency_penalty",
                            "repeat_penalty",
                            "seed",
                        )
                    },
                    "timeout_seconds": provider.timeout_seconds,
                    "fallback": provider.fallback,
                    "api_key_masked": masked_key,
                    "is_default": name == config.default_provider,
                }
            )

        providers.sort(key=lambda p: p["priority"])  # type: ignore[arg-type,return-value]
        return {
            "default_provider": config.default_provider,
            "default_provider_priority": config.default_provider_priority,
            "providers": providers,
        }

    # ------------------------------------------------------------------
    # Sprint 10: Memory privacy commands (REQ-170â€“179, REQ-210â€“215)
    # ------------------------------------------------------------------

    def _caller_rank(self, request: dict) -> int:
        """Return the integer rank from ``request.meta.rank`` (0 if absent)."""
        meta = request.get("meta") or {}
        try:
            return int(meta.get("rank", 0))
        except (TypeError, ValueError):
            return 0

    def _caller_username(self, request: dict) -> str:
        """Return the caller's username from ``request.meta.username`` or ''."""
        meta = request.get("meta") or {}
        return str(meta.get("username", "")).strip()

    def _is_authorized_forget(self, request: dict) -> bool:
        """Return True if the caller has sufficient rank for ``forget.user`` (REQ-173)."""
        min_rank = 2  # default moderator rank
        if self._get_config:
            try:
                cfg = self._get_config()
                min_rank = cfg.memory_commands.forget_min_rank
            except Exception:
                pass
        return self._caller_rank(request) >= min_rank

    def _is_authorized_inspect(self, request: dict, target_username: str) -> bool:
        """Return True if the caller may inspect *target_username* (REQ-211).

        Self-inspection is always allowed; inspecting others requires min_rank.
        """
        caller = self._caller_username(request)
        if caller and caller.lower() == target_username.lower():
            return True  # self-inspection
        min_rank = 2
        if self._get_config:
            try:
                cfg = self._get_config()
                min_rank = cfg.memory_commands.forget_min_rank  # same gate for inspect
            except Exception:
                pass
        return self._caller_rank(request) >= min_rank

    async def _handle_forget_user(self, request: dict) -> dict:
        """Handle ``forget.user`` command (REQ-170â€“176).

        Request: ``{"command": "forget.user", "username": <str>, "meta": {"rank": N}}``
        Reply:   ``{"service": "llm", "command": "forget.user", "success": true,
                     "data": {"deleted": N}}``
        """
        username = str(request.get("username") or "").strip()
        if not username:
            return {
                "service": self.service_name,
                "command": "forget.user",
                "success": False,
                "error": "Missing 'username' field",
            }

        # Authorization (REQ-173).
        if not self._is_authorized_forget(request):
            caller = self._caller_username(request) or "<unknown>"
            self.logger.warning(
                "audit: forget.user DENIED â€” caller=%s rank=%d target=%s",
                caller,
                self._caller_rank(request),
                username,
            )
            return {
                "service": self.service_name,
                "command": "forget.user",
                "success": False,
                "error": "unauthorized",
            }

        # Provider unavailable (REQ-176).
        provider = self._memory_provider
        if provider is None:
            return {
                "service": self.service_name,
                "command": "forget.user",
                "success": False,
                "error": "memory provider not available",
            }

        try:
            if self.forget_conversations is not None:
                await self.forget_conversations()
            deleted = await provider.forget_user(username)
        except Exception as exc:
            self.logger.error("forget.user failed for '%s': %s", username, exc, exc_info=True)
            return {
                "service": self.service_name,
                "command": "forget.user",
                "success": False,
                "error": str(exc),
            }

        caller = self._caller_username(request) or "<unknown>"
        self.logger.info(
            "audit: forget.user by=%s target=%s deleted=%d",
            caller,
            username,
            deleted,
        )
        return {
            "service": self.service_name,
            "command": "forget.user",
            "success": True,
            "data": {"deleted": deleted},
        }

    async def _handle_inspect_user(self, request: dict) -> dict:
        """Handle ``inspect.user`` command (REQ-210â€“215).

        Request: ``{"command": "inspect.user", "username": <str>, "meta": {...}}``
        Reply:   ``{"service": "llm", "command": "inspect.user", "success": true,
                     "data": {"username": ..., "facts": [...], "total": N}}``

        Facts are projected to ``{summary, category, created_at, importance}``
        with no embeddings (REQ-210).  Ordered by importance + recency (REQ-212).
        """
        username = str(request.get("username") or "").strip()
        if not username:
            return {
                "service": self.service_name,
                "command": "inspect.user",
                "success": False,
                "error": "Missing 'username' field",
            }

        # Authorization (REQ-211).
        if not self._is_authorized_inspect(request, username):
            self.logger.warning(
                "audit: inspect.user DENIED â€” caller=%s rank=%d target=%s",
                self._caller_username(request) or "<unknown>",
                self._caller_rank(request),
                username,
            )
            return {
                "service": self.service_name,
                "command": "inspect.user",
                "success": False,
                "error": "unauthorized",
            }

        provider = self._memory_provider
        if provider is None:
            return {
                "service": self.service_name,
                "command": "inspect.user",
                "success": False,
                "error": "memory provider not available",
            }

        limit = 50
        if self._get_config:
            try:
                cfg = self._get_config()
                limit = cfg.memory_commands.inspect_limit
            except Exception:
                pass

        try:
            store = provider._store
            records = await store.get_all(where={"user": username})
        except Exception as exc:
            self.logger.error("inspect.user get_all failed for '%s': %s", username, exc)
            return {
                "service": self.service_name,
                "command": "inspect.user",
                "success": False,
                "error": str(exc),
            }

        # Project + sort by importance (desc) then created_at (desc) (REQ-212).
        def _sort_key(r: dict) -> tuple:
            meta = r.get("metadata") or {}
            importance = int(meta.get("importance", 1))
            created = str(meta.get("created_at", ""))
            return (-importance, created)

        sorted_records = sorted(records, key=_sort_key)
        capped = sorted_records[:limit]

        facts = []
        for r in capped:
            meta = r.get("metadata") or {}
            facts.append(
                {
                    "summary": r.get("document", ""),
                    "category": meta.get("category", ""),
                    "created_at": meta.get("created_at", ""),
                    "importance": int(meta.get("importance", 1)),
                }
            )

        return {
            "service": self.service_name,
            "command": "inspect.user",
            "success": True,
            "data": {
                "username": username,
                "facts": facts,
                "total": len(records),
                "returned": len(facts),
            },
        }
