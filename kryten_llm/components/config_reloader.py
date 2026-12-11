"""Configuration hot-reload support for kryten-llm.

Phase 6: Implements SIGHUP-based configuration reload without service restart.

Example:
    >>> reloader = ConfigReloader(config_path, on_reload=service.reload_config)
    >>> reloader.setup_signal_handler()
    >>> # Later: send SIGHUP to reload config
    >>> # kill -HUP <pid>
"""

import asyncio
import copy
import hashlib
import hmac
import json
import logging
import os
import signal
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Awaitable, Callable, Optional

from pydantic import BaseModel

from kryten_llm.models.config import LLMConfig

logger = logging.getLogger(__name__)
_MISSING = object()


def _document_fingerprint(document: dict) -> str:
    payload = json.dumps(
        document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def _merge_source_document(original: object, current: object, candidate: object) -> object:
    """Preserve source-only comments and secret placeholders while applying model changes."""
    if isinstance(current, dict) and isinstance(candidate, dict):
        result = copy.deepcopy(original) if isinstance(original, dict) else {}
        for name in current.keys() | candidate.keys():
            source_value = original.get(name, _MISSING) if isinstance(original, dict) else _MISSING
            if name in candidate:
                result[name] = _merge_source_document(
                    source_value,
                    current.get(name, _MISSING),
                    candidate[name],
                )
            else:
                result.pop(name, None)
        return result
    if candidate == current:
        return copy.deepcopy(original) if original is not _MISSING else copy.deepcopy(candidate)
    return copy.deepcopy(candidate)


class ConfigReloader:
    """Handles configuration reload on SIGHUP signal.

    Implements hot-reload for configuration changes without restarting
    the service. Only safe changes are applied; unsafe changes (like
    NATS URL or channel changes) are logged as warnings.

    Safe changes that can be hot-reloaded:
        - Trigger configurations (probabilities, patterns, enabled status)
        - Rate limits (global, per-user, per-trigger)
        - Personality settings (prompts, response styles)
        - Spam detection settings
        - Logging configuration
        - LLM provider settings (API keys, models, temperatures)

    Unsafe changes (require restart):
        - NATS connection settings
        - Channel configuration
        - Service name changes

    Attributes:
        config_path: Path to the configuration file
        on_reload: Callback function called with new config after reload
        current_config: Currently active configuration
    """

    def __init__(
        self,
        config_path: Path | str,
        on_reload: Optional[Callable[["LLMConfig"], Awaitable[None]]] = None,
        current_config: Optional[LLMConfig] = None,
    ):
        """Initialize the config reloader.

        Args:
            config_path: Path to the configuration JSON file
            on_reload: Async callback to invoke after successful reload
            current_config: Current configuration for change detection
        """
        self.config_path = Path(config_path) if isinstance(config_path, str) else config_path
        self.on_reload = on_reload
        self.current_config = current_config
        self._reload_lock = asyncio.Lock()
        self._reload_in_progress = False

        logger.debug(f"ConfigReloader initialized for {self.config_path}")

    def setup_signal_handler(self) -> bool:
        """Register SIGHUP handler for config reload (POSIX only).

        On Windows, SIGHUP is not available, so this method logs a warning
        and returns False.

        Returns:
            True if signal handler was registered, False otherwise
        """
        if not hasattr(signal, "SIGHUP"):
            logger.warning(
                "SIGHUP not available on this platform (Windows). "
                "Hot-reload via signal is disabled. Use API endpoint instead."
            )
            return False

        # Get the current event loop to schedule async reload
        try:
            loop = asyncio.get_running_loop()

            def sighup_handler():
                """Handle SIGHUP signal by scheduling config reload."""
                logger.info("Received SIGHUP signal, initiating config reload...")
                asyncio.create_task(self.reload_config())

            loop.add_signal_handler(signal.SIGHUP, sighup_handler)
            logger.info(f"SIGHUP handler registered for config reload from {self.config_path}")
            return True

        except RuntimeError:
            # No running event loop
            logger.warning("No running event loop, cannot register SIGHUP handler")
            return False

    def source_document(self) -> dict:
        """Read the complete source document without applying model defaults."""
        with self.config_path.open(encoding="utf-8") as source:
            document = json.load(source)
        if not isinstance(document, dict):
            raise ValueError("The source configuration must be a JSON object")
        return document

    def source_snapshot(self) -> dict:
        """Return the source document and optimistic-concurrency fingerprint."""
        document = self.source_document()
        return {
            "settings": document,
            "fingerprint": _document_fingerprint(document),
            "path": str(self.config_path.resolve()),
        }

    async def save_config(self, new_config: LLMConfig, expected_fingerprint: str) -> dict:
        """Atomically persist a fully validated config while preserving source-only data."""
        async with self._reload_lock:
            document = self.source_document()
            fingerprint = _document_fingerprint(document)
            if not hmac.compare_digest(expected_fingerprint, fingerprint):
                return {
                    "success": False,
                    "code": "conflict",
                    "error": "The source config changed. Refresh before saving.",
                }

            current_model = self.current_config or LLMConfig.model_validate(document)
            current = BaseModel.model_dump(current_model, mode="json")
            candidate = BaseModel.model_dump(new_config, mode="json")
            merged = _merge_source_document(document, current, candidate)
            if not isinstance(merged, dict):
                raise ValueError("The merged source configuration is invalid")
            validated = LLMConfig.model_validate(merged)
            valid, errors = validated.validate_config()
            if not valid:
                raise ValueError("Configuration validation failed: " + "; ".join(errors))

            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_name = ""
            try:
                with NamedTemporaryFile(
                    "w",
                    encoding="utf-8",
                    dir=self.config_path.parent,
                    prefix=f".{self.config_path.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as temporary:
                    temporary_name = temporary.name
                    json.dump(merged, temporary, ensure_ascii=False, indent=2, allow_nan=False)
                    temporary.write("\n")
                    temporary.flush()
                    os.fsync(temporary.fileno())
                existing_mode = stat.S_IMODE(self.config_path.stat().st_mode)
                os.chmod(temporary_name, existing_mode)
                os.replace(temporary_name, self.config_path)
            finally:
                if temporary_name:
                    Path(temporary_name).unlink(missing_ok=True)

            logger.info("Configuration source saved atomically: %s", self.config_path)
            return {
                "success": True,
                "fingerprint": _document_fingerprint(merged),
                "path": str(self.config_path.resolve()),
            }

    async def reload_config(self) -> dict:
        """Reload configuration from file.

        Steps:
        1. Load new configuration file
        2. Validate the new configuration
        3. Detect safe vs unsafe changes
        4. Apply new configuration if valid
        5. Call on_reload callback with new config

        Returns:
            Dictionary with:
                - success (bool): Whether reload succeeded
                - message (str): Human-readable result
                - changes (dict): What changed (field: "old -> new")
                - warnings (list): Unsafe changes that require restart
                - errors (list): Validation errors if failed
        """
        if self._reload_in_progress:
            return {
                "success": False,
                "message": "Reload already in progress",
                "changes": {},
                "warnings": [],
                "errors": ["Another reload operation is in progress"],
            }

        async with self._reload_lock:
            self._reload_in_progress = True
            try:
                return await self._do_reload()
            finally:
                self._reload_in_progress = False

    async def _do_reload(self) -> dict:
        """Internal reload implementation."""
        changes: dict[str, str] = {}
        warnings: list[str] = []

        # Step 1: Load new config file
        try:
            logger.info(f"Loading configuration from {self.config_path}")
            new_config = LLMConfig.load(self.config_path)
        except FileNotFoundError:
            error_msg = f"Configuration file not found: {self.config_path}"
            logger.error(error_msg)
            return {
                "success": False,
                "message": "Configuration file not found",
                "changes": {},
                "warnings": [],
                "errors": [error_msg],
            }
        except Exception as e:
            error_msg = f"Failed to load configuration: {e}"
            logger.error(error_msg, exc_info=True)
            return {
                "success": False,
                "message": "Configuration validation failed",
                "changes": {},
                "warnings": [],
                "errors": [error_msg],
            }

        # Step 2: Detect changes
        if self.current_config:
            changes, warnings = self._detect_changes(self.current_config, new_config)

        # Step 3: Check for unsafe changes
        if warnings:
            logger.warning(f"Unsafe changes detected (require restart): {warnings}")

        # Step 4: Apply new configuration
        old_config = self.current_config
        self.current_config = new_config

        # Step 5: Call callback
        if self.on_reload:
            try:
                if asyncio.iscoroutinefunction(self.on_reload):
                    await self.on_reload(new_config)
                else:
                    self.on_reload(new_config)
            except Exception as e:
                # Rollback on callback error
                self.current_config = old_config
                error_msg = f"Reload callback failed: {e}"
                logger.error(error_msg, exc_info=True)
                return {
                    "success": False,
                    "message": "Reload callback failed, configuration rolled back",
                    "changes": {},
                    "warnings": warnings,
                    "errors": [error_msg],
                }

        # Log success
        if changes:
            logger.info(f"Configuration reloaded with changes: {changes}")
        else:
            logger.info("Configuration reloaded (no changes detected)")

        return {
            "success": True,
            "message": "Configuration reloaded successfully",
            "changes": changes,
            "warnings": warnings,
            "errors": [],
        }

    def _detect_changes(
        self, old_config: LLMConfig, new_config: LLMConfig
    ) -> tuple[dict[str, str], list[str]]:
        """Detect changes between old and new configuration.

        Args:
            old_config: Previous configuration
            new_config: New configuration

        Returns:
            Tuple of (changes dict, warnings list)
        """
        changes: dict[str, str] = {}
        warnings: list[str] = []

        # Check unsafe changes (require restart)
        if old_config.nats.url != new_config.nats.url:
            warnings.append(
                f"nats.url changed ({old_config.nats.url} -> {new_config.nats.url}), "
                "requires restart to apply"
            )

        old_channels = old_config.channels
        new_channels = new_config.channels
        if old_channels != new_channels:
            warnings.append("channels configuration changed, requires restart to apply")

        if old_config.service_metadata.service_name != new_config.service_metadata.service_name:
            warnings.append("service_name changed, requires restart to apply")

        # Check safe changes
        if old_config.default_provider != new_config.default_provider:
            changes["default_provider"] = (
                f"{old_config.default_provider} -> {new_config.default_provider}"
            )

        # Trigger changes
        old_trigger_names = {t.name for t in old_config.triggers}
        new_trigger_names = {t.name for t in new_config.triggers}

        added_triggers = new_trigger_names - old_trigger_names
        removed_triggers = old_trigger_names - new_trigger_names

        if added_triggers:
            changes["triggers_added"] = ", ".join(sorted(added_triggers))
        if removed_triggers:
            changes["triggers_removed"] = ", ".join(sorted(removed_triggers))

        # Rate limit changes
        if old_config.rate_limits != new_config.rate_limits:
            changes["rate_limits"] = "updated"

        # Spam detection changes
        if old_config.spam_detection != new_config.spam_detection:
            changes["spam_detection"] = "updated"

        # Personality changes
        if old_config.personality != new_config.personality:
            changes["personality"] = "updated"

        # LLM provider changes
        old_providers = set(old_config.llm_providers.keys())
        new_providers = set(new_config.llm_providers.keys())

        if old_providers != new_providers:
            added = new_providers - old_providers
            removed = old_providers - new_providers
            if added:
                changes["llm_providers_added"] = ", ".join(sorted(added))
            if removed:
                changes["llm_providers_removed"] = ", ".join(sorted(removed))

        return changes, warnings
