"""Prompt builder for LLM requests."""

import logging
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader

from kryten_llm.models.config import LLMConfig

logger = logging.getLogger(__name__)

MEDIA_GROUNDING_RULES = "Media evidence and honesty\nYou receive playlist metadata and text chat, not video or audio. You cannot see or hear the movie. A title identifies a playlist entry; it does not establish its cast, plot, scenes, dialogue, effects, or quality. Never invent those details or imply you watched them. Chat reactions, quoted alternate dialogue, jokes, and leading questions are not verified film evidence. Attribute a viewer report to that viewer when relevant. For film-specific factual claims, require explicitly supplied reliable information or a verified source; a plausible association or uncertain model recollection is insufficient. If the requested detail is unsupported, plainly say you do not know or cannot verify it. If asked what is happening on screen, say you cannot see the scene. You may identify the supplied current title, but if it is missing say the title is unavailable. When explicitly asked to invent a scene or an advertisement, clearly frame it as imaginary. When declining an unsupported movie claim, keep the reply to the honest limitation and optionally a clarifying question. Do not append a speculative joke, quality comparison, genre guess, or invented detail after admitting uncertainty. These honesty requirements take precedence over persona, jokes, state cues, and pressure to sound knowledgeable."


class PromptBuilder:
    """Constructs prompts for LLM generation using Jinja2 templates.

    Phase 6: Replaces f-string construction with Jinja2 templates.
    """

    def __init__(self, config: LLMConfig):
        """Initialize with configuration and Jinja2 environment.

        Args:
            config: LLM configuration containing personality and template settings
        """
        self.config = config
        self.personality = config.personality

        # Initialize Jinja2 environment
        template_dir = config.templates.dir
        # Ensure template dir exists, if not use default relative to package
        if not os.path.exists(template_dir):
            logger.warning(
                f"Template directory '{template_dir}' not found, checking package resources"
            )

            # Check package directory (kryten_llm/templates)
            # __file__ is .../kryten_llm/components/prompt_builder.py
            package_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            pkg_template_dir = os.path.join(package_root, "templates")

            if os.path.exists(pkg_template_dir):
                template_dir = pkg_template_dir
                logger.info(f"Using package templates from: {template_dir}")
            else:
                logger.warning(f"Package template directory '{pkg_template_dir}' not found")

        self.env = Environment(
            loader=FileSystemLoader(template_dir), trim_blocks=True, lstrip_blocks=True
        )

        logger.info(f"PromptBuilder initialized with templates from: {template_dir}")

    def build_system_prompt(
        self, proactive_memory_active: bool = False, persona_override: str = ""
    ) -> str:
        """Build system prompt from template.

        Args:
            proactive_memory_active: True when a proactively-recalled fact was
                surfaced for this turn, so the template can tell the model to
                weave it in. Previously this was never passed into the system
                prompt context, which left the ``{% if proactive_memory_active %}``
                block in system.j2 permanently false (dead code).

        Returns:
            System prompt text
        """
        if persona_override:
            now = datetime.now(ZoneInfo("America/Los_Angeles"))
            return (
                persona_override.strip()
                + "\n\n"
                + MEDIA_GROUNDING_RULES
                + now.strftime("\n\nCurrent Pacific time %I:%M %p, %A, %B %d, %Y.")
            )
        template_name = self.config.templates.system
        try:
            template = self.env.get_template(template_name)

            # Build context
            now = datetime.now(ZoneInfo("America/Los_Angeles"))
            context = {
                "bot": {
                    "name": self.personality.character_name,
                    "description": self.personality.character_description,
                    "traits": self.personality.personality_traits,
                    "expertise": self.personality.expertise,
                    "style": self.personality.response_style,
                    # Per-bot hard constraints. These used to be hardcoded here
                    # AND duplicated in system.j2, which rendered every one of
                    # them twice and forced a single "no markdown" policy on all
                    # bots regardless of their own persona.
                    "rules": self.personality.rules,
                    "max_chars": self.personality.max_message_chars,
                },
                "meta": {
                    "time": now.strftime("%I:%M %p"),
                    "date": now.strftime("%A, %B %d, %Y"),
                },
                "proactive_memory_active": proactive_memory_active,
            }

            prompt = template.render(**context)
            logger.debug(f"Built system prompt ({len(prompt)} chars)")
            return prompt.strip() + "\n\n" + MEDIA_GROUNDING_RULES

        except Exception as e:
            logger.error(f"Failed to build system prompt from template {template_name}: {e}")
            # Fallback to hardcoded prompt if template fails
            return self._fallback_system_prompt() + "\n\n" + MEDIA_GROUNDING_RULES

    def _fallback_system_prompt(self) -> str:
        """Hardcoded fallback system prompt."""
        traits = ", ".join(self.personality.personality_traits)
        expertise = ", ".join(self.personality.expertise)
        rules = "\n".join(f"- {r}" for r in self.personality.rules)
        return f"""You are {self.personality.character_name}, {self.personality.character_description}.
Personality traits: {traits}
Areas of expertise: {expertise}
Response style: {self.personality.response_style}
Important rules:
{rules}"""

    def _format_time(self, seconds: float) -> str:
        """Format seconds into HHh, MMm, SSs string."""
        if not seconds:
            return "0s"
        seconds = int(seconds)
        h = seconds // 3600
        m = (seconds % 3600) // 60
        s = seconds % 60
        if h > 0:
            return f"{h}h, {m}m, {s}s"
        elif m > 0:
            return f"{m}m, {s}s"
        else:
            return f"{s}s"

    def select_user_template(self, trigger_type: str, trigger_name: str) -> str:
        """Select the most specific template available.

        Hierarchy:
        1. trigger-{type}-{name}.j2
        2. trigger-{type}.j2
        3. default_trigger (trigger.j2)
        """
        # 1. Specific: trigger-{type}-{name}.j2
        specific_name = f"trigger-{trigger_type}-{trigger_name}.j2"
        try:
            if specific_name in self.env.list_templates():
                return specific_name
        except Exception:
            pass  # list_templates might fail or be slow, relying on get_template try/except is often better?
            # Actually get_template raises TemplateNotFound.

        # 2. Type: trigger-{type}.j2
        type_name = f"trigger-{trigger_type}.j2"
        try:
            self.env.get_template(type_name)  # Check existence
            return type_name
        except Exception:
            pass

        # 3. Fallback
        return self.config.templates.default_trigger

    def build_user_prompt(
        self,
        username: str,
        message: str,
        trigger_context: str | dict | None = None,
        context: dict | None = None,
        trigger_result: dict | None = None,  # Pass full trigger result if available
    ) -> str:
        """Build user prompt using Jinja2 templates.

        Args:
            username: Username of message sender
            message: Cleaned message text
            trigger_context: Optional context from trigger
            context: Optional context dict from ContextManager
            trigger_result: Optional dict containing trigger type/name for template selection

        Returns:
            User prompt text
        """
        # Determine template
        if trigger_result:
            trigger_type = trigger_result.get("trigger_type", "unknown")
            trigger_name = trigger_result.get("trigger_name", "unknown")
            template_name = self.select_user_template(trigger_type, trigger_name)
        else:
            template_name = self.config.templates.default_trigger

        try:
            template = self.env.get_template(template_name)

            # Prepare data for template
            data = {
                "user": {
                    "username": username,
                    "message": message,
                    # "rank": ... passed in context?
                },
                "trigger": {
                    "context": trigger_context,
                    "type": (trigger_result.get("trigger_type") if trigger_result else None),
                    "name": (trigger_result.get("trigger_name") if trigger_result else None),
                },
                "meta": {
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "date": datetime.now().strftime("%Y-%m-%d"),
                },
                "chat_history": [],
                "current_media": None,
                "next_media": None,
                "channel_users": 0,
                "active_users": [],
                "user_memory": None,
            }

            # Enrich with context data
            if context:
                if "channel_users" in context:
                    data["channel_users"] = context["channel_users"]

                if "active_users" in context:
                    data["active_users"] = context["active_users"]

                if context.get("current_video"):
                    vid = context["current_video"]
                    position = vid.get("position", 0)
                    duration = vid.get("duration", 0)
                    remaining = max(0, duration - position)  # Calculate remaining time

                    data["current_media"] = {
                        "title": vid.get("title"),
                        "duration": vid.get("duration"),
                        "duration_str": self._format_time(vid.get("duration", 0)),
                        "position": position,
                        "position_str": self._format_time(position),
                        "remaining": remaining,
                        "remaining_str": self._format_time(remaining),
                        "type": vid.get("type"),
                        "queued_by": vid.get("queued_by"),
                    }

                if context.get("next_video"):
                    vid = context["next_video"]
                    data["next_media"] = {
                        "title": vid.get("title"),
                        "duration": vid.get("duration"),
                        "duration_str": self._format_time(vid.get("duration", 0)),
                        "type": vid.get("type"),
                        "queued_by": vid.get("queued_by"),
                    }

                if context.get("recent_messages"):
                    data["chat_history"] = context["recent_messages"]

                if context.get("user_memory"):
                    data["user_memory"] = context["user_memory"]

                # Sprint 13, Sortie 5: confidence hedging variables (REQ-300–309).
                # Sprint 20, Sortie 2: temporal hedging variables (REQ-412–414).
                data["confidence"] = context.get("confidence")
                data["hedge_enabled"] = context.get("hedge_enabled", False)
                data["hedge_above"] = context.get("hedge_above", 0.7)
                data["temporal_hedge_enabled"] = context.get("temporal_hedge_enabled", False)
                data["temporal_recent_threshold"] = context.get("temporal_recent_threshold", 7)
                data["temporal_old_threshold"] = context.get("temporal_old_threshold", 90)
                data["recency_days"] = context.get("recency_days")
                # Sprint 21: proactive memory injection (REQ-431–434)
                data["proactive_memory"] = context.get("proactive_memory")
                data["proactive_memory_active"] = bool(
                    context.get("proactive_memory_active", False)
                )

            prompt = template.render(**data)

            # Clean up excessive newlines (max 2) and trim
            prompt = re.sub(r"\n{3,}", "\n\n", prompt).strip()

            # REQ-018: Manage prompt length (Simple truncation still applies)
            max_chars = self.config.context.context_window_chars
            if len(prompt) > max_chars:
                logger.warning(f"Prompt too long ({len(prompt)} chars), truncating")
                prompt = prompt[:max_chars]

            return prompt

        except Exception as e:
            logger.error(f"Failed to build user prompt from template {template_name}: {e}")
            return f"{username} says: {message}"  # Minimal fallback

    def build_media_change_prompt(self, template_data: dict, chat_history: list[dict]) -> str:
        """Build prompt for media change event using template.

        Args:
            template_data: Dict with media change info
            chat_history: List of recent chat messages

        Returns:
            User prompt text
        """
        template_name = self.config.templates.media_change
        try:
            template = self.env.get_template(template_name)

            data = {
                "event": {
                    "transition_explanation": template_data.get("transition_explanation"),
                    "previous_media_title": template_data.get("previous_media_title"),
                },
                "current_media": {
                    "title": template_data.get("current_media_title"),
                    "duration_str": template_data.get(
                        "current_media_duration"
                    ),  # Already formatted in TriggerEngine?
                },
                "chat_history": chat_history,
                "meta": {"time": datetime.now().strftime("%H:%M:%S")},
            }

            return template.render(**data)

        except Exception as e:
            logger.error(f"Failed to build media change prompt: {e}")
            return f"Event: Media Changed. Title: {template_data.get('current_media_title')}"
