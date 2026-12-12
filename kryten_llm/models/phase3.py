"""Phase 3 data models for multi-provider LLM and context management."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional


@dataclass
class VideoMetadata:
    """Current video information from CyTube.

    Phase 3: Tracks current video for context injection (REQ-008, REQ-009).
    """

    title: str
    duration: int  # seconds
    type: str  # "yt", "vm", "dm", etc.
    queued_by: str
    timestamp: datetime
    start_time: Optional[float] = None
    current_position: Optional[float] = None  # Current playback position in seconds


@dataclass
class ChatMessage:
    """A chat message for history buffer.

    Phase 3: Stored in rolling buffer for context injection (REQ-010).
    """

    username: str
    message: str
    timestamp: datetime


@dataclass
class LLMRequest:
    """Request to LLM provider.

    Phase 3: Enhanced with preferred_provider for trigger-specific routing (REQ-004).
    Phase 7f: Optional ``response_format`` for native structured output (REQ-014).
    Sprint 15: ``provider_list`` overrides the entire priority list when set (REQ-315).

    ``temperature`` and ``max_tokens`` are optional: when left ``None`` the
    selected provider's own configured values are used (so each provider in a
    fallback chain honours its own sampling settings). Set them explicitly to
    override on a per-request basis.
    """

    system_prompt: str
    user_prompt: str
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    preferred_provider: Optional[str] = None
    response_format: Optional[dict] = None
    provider_list: Optional[List[str]] = None
    """Explicit provider priority list from tier routing (REQ-315).
    When set, bypasses preferred_provider and default_provider_priority."""
    reasoning_effort: Optional[str] = None
    """Override the selected provider's reasoning effort; None inherits its setting."""
    top_p: Optional[float] = None
    top_k: Optional[int] = None
    min_p: Optional[float] = None
    presence_penalty: Optional[float] = None
    frequency_penalty: Optional[float] = None
    repeat_penalty: Optional[float] = None
    seed: Optional[int] = None
    messages: Optional[List[dict]] = None
    """Explicit reconstructed roles. Fresh context is supplied once, not saved as dialogue."""
    tools: Optional[List[dict]] = None
    tool_choice: Optional[str] = None
    current_media: Optional[dict] = None
    """Trusted playback metadata for lookup grounding; never other users' chat."""


@dataclass
class LLMResponse:
    """Response from LLM provider.

    Phase 3: Includes provider metrics for logging and monitoring (REQ-006).
    """

    content: str
    provider_used: str
    model_used: str
    tokens_used: Optional[int] = None
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    response_time: float = 0.0
    finish_reason: Optional[str] = None
    reasoning_tokens: Optional[int] = None
    request_parameters: dict = field(default_factory=dict)
    """Actual generation fields sent on the successful attempt; excludes prompts and headers."""
    api_mode: Optional[str] = None
    """Actual endpoint used by the successful provider."""
    tool_calls: List[dict] = field(default_factory=list)
    request_messages: List[dict] = field(default_factory=list)
    tool_evidence: List[dict] = field(default_factory=list)
