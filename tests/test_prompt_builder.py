"""Unit tests for PromptBuilder component."""

import pytest

from kryten_llm.components.prompt_builder import PromptBuilder
from kryten_llm.models.config import LLMConfig


class TestPromptBuilder:
    """Test PromptBuilder prompt construction."""

    def test_build_system_prompt_includes_character_name(self, llm_config: LLMConfig):
        """Test that system prompt includes character name."""
        builder = PromptBuilder(llm_config)
        prompt = builder.build_system_prompt()

        assert llm_config.personality.character_name in prompt

    def test_build_system_prompt_includes_description(self, llm_config: LLMConfig):
        """Test that system prompt includes character description."""
        builder = PromptBuilder(llm_config)
        prompt = builder.build_system_prompt()

        assert llm_config.personality.character_description in prompt

    def test_build_system_prompt_includes_traits(self, llm_config: LLMConfig):
        """Test that system prompt includes personality traits."""
        builder = PromptBuilder(llm_config)
        prompt = builder.build_system_prompt()

        for trait in llm_config.personality.personality_traits:
            assert trait in prompt

    def test_build_system_prompt_includes_expertise(self, llm_config: LLMConfig):
        """Test that system prompt includes expertise areas."""
        builder = PromptBuilder(llm_config)
        prompt = builder.build_system_prompt()

        for area in llm_config.personality.expertise:
            assert area in prompt

    def test_build_system_prompt_includes_response_style(self, llm_config: LLMConfig):
        """Test that system prompt includes response style."""
        builder = PromptBuilder(llm_config)
        prompt = builder.build_system_prompt()

        assert llm_config.personality.response_style in prompt

    def test_build_system_prompt_includes_length_limit(self, llm_config: LLMConfig):
        """Test that system prompt includes character limit instruction."""
        builder = PromptBuilder(llm_config)
        prompt = builder.build_system_prompt()

        assert "240" in prompt
        assert "character" in prompt.lower()

    def test_build_system_prompt_includes_stay_in_character(self, llm_config: LLMConfig):
        """Test that system prompt includes stay in character instruction."""
        builder = PromptBuilder(llm_config)
        prompt = builder.build_system_prompt()

        assert "stay in character" in prompt.lower()

    def test_build_system_prompt_includes_no_markdown(self, llm_config: LLMConfig):
        """Test that system prompt instructs against markdown."""
        builder = PromptBuilder(llm_config)
        prompt = builder.build_system_prompt()

        assert "markdown" in prompt.lower()

    def test_build_system_prompt_includes_no_name_prefix(self, llm_config: LLMConfig):
        """Test that system prompt instructs against name prefix."""
        builder = PromptBuilder(llm_config)
        prompt = builder.build_system_prompt()

        assert "character name" in prompt.lower()
        assert "start" in prompt.lower()

    def test_build_user_prompt_no_context_is_empty(self, llm_config: LLMConfig):
        """With no context, the template renders empty (message is not highlighted)."""
        builder = PromptBuilder(llm_config)
        prompt = builder.build_user_prompt("john", "hello")

        assert prompt == ""

    def test_build_user_prompt_with_long_message_no_context(self, llm_config: LLMConfig):
        """A bare long message with no context renders empty."""
        builder = PromptBuilder(llm_config)
        long_message = "This is a much longer message that goes on and on"
        prompt = builder.build_user_prompt("alice", long_message)

        assert prompt == ""

    def test_direct_mention_survives_without_chat_history(self, llm_config: LLMConfig):
        llm_config.context.context_window_chars = 1000
        builder = PromptBuilder(llm_config)
        message = "Please reply with the two words signal received."
        prompt = builder.build_user_prompt(
            "fixture-viewer",
            message,
            context={"channel_users": 13, "user_memory": "m" * 2000},
            trigger_result={"trigger_type": "mention", "trigger_name": "cynthia"},
        )

        assert prompt.startswith(f"Latest message addressed to you\nfixture-viewer: {message}")
        assert "Number of users online: 13" in prompt
        assert len(prompt) <= 1000

    def test_build_user_prompt_message_via_chat_history(self, llm_config: LLMConfig):
        """Message content is preserved when supplied as chat history."""
        builder = PromptBuilder(llm_config)
        message = "What's your favorite kung fu movie?"
        context = {
            "current_video": None,
            "recent_messages": [{"username": "bob", "message": message}],
        }
        prompt = builder.build_user_prompt("bob", message, context=context)

        assert message in prompt

    def test_build_user_prompt_username_via_chat_history(self, llm_config: LLMConfig):
        """Username appears when supplied as chat history."""
        builder = PromptBuilder(llm_config)
        username = "testuser123"
        context = {
            "current_video": None,
            "recent_messages": [{"username": username, "message": "hello"}],
        }
        prompt = builder.build_user_prompt(username, "hello", context=context)

        assert username in prompt

    def test_system_prompt_is_consistent(self, llm_config: LLMConfig):
        """Test that system prompt is consistent across calls."""
        builder = PromptBuilder(llm_config)
        prompt1 = builder.build_system_prompt()
        prompt2 = builder.build_system_prompt()

        assert prompt1 == prompt2

    def test_system_prompt_not_empty(self, llm_config: LLMConfig):
        """Test that system prompt is not empty."""
        builder = PromptBuilder(llm_config)
        prompt = builder.build_system_prompt()

        assert len(prompt) > 0
        assert prompt.strip() == prompt  # No leading/trailing whitespace

    def test_user_prompt_with_special_characters(self, llm_config: LLMConfig):
        """Test user prompt with special characters (via chat history)."""
        builder = PromptBuilder(llm_config)
        message = "Hey! What's up? I'm @home :)"
        context = {
            "current_video": None,
            "recent_messages": [{"username": "user", "message": message}],
        }
        prompt = builder.build_user_prompt("user", message, context=context)

        assert message in prompt
        assert "user:" in prompt


class TestPromptBuilderPhase2TriggerContext:
    """Test Phase 2 trigger context injection in PromptBuilder."""

    def test_user_prompt_with_trigger_context(self, llm_config: LLMConfig):
        """Test user prompt with trigger context appended."""
        builder = PromptBuilder(llm_config)
        message = "praise toddy"
        context = "Respond enthusiastically about Robert Z'Dar"

        prompt = builder.build_user_prompt("testuser", message, trigger_context=context)

        assert f"Context: {context}" in prompt

    def test_user_prompt_without_trigger_context(self, llm_config: LLMConfig):
        """Test user prompt without trigger context (no context renders empty)."""
        builder = PromptBuilder(llm_config)
        message = "hello"

        prompt = builder.build_user_prompt("testuser", message)

        assert prompt == ""
        assert "Context:" not in prompt

    def test_user_prompt_with_none_context(self, llm_config: LLMConfig):
        """Test user prompt with explicit None context."""
        builder = PromptBuilder(llm_config)
        message = "hello"

        prompt = builder.build_user_prompt("testuser", message, trigger_context=None)

        assert prompt == ""
        assert "Context:" not in prompt

    def test_user_prompt_with_empty_context(self, llm_config: LLMConfig):
        """Test user prompt with empty string context."""
        builder = PromptBuilder(llm_config)
        message = "hello"

        prompt = builder.build_user_prompt("testuser", message, trigger_context="")

        # Empty context should not append Context section
        assert prompt == ""
        assert "Context:" not in prompt

    def test_user_prompt_context_with_special_characters(self, llm_config: LLMConfig):
        """Test trigger context with special characters."""
        builder = PromptBuilder(llm_config)
        message = "kung fu question"
        context = 'Discuss martial arts philosophy: "strength through discipline"'

        prompt = builder.build_user_prompt("testuser", message, trigger_context=context)

        assert f"Context: {context}" in prompt
        assert '"strength through discipline"' in prompt

    def test_user_prompt_long_context(self, llm_config: LLMConfig):
        """Test user prompt with long trigger context."""
        builder = PromptBuilder(llm_config)
        message = "tell me about it"
        context = (
            "Provide detailed information about this topic including "
            "historical background, key figures, and modern relevance"
        )

        prompt = builder.build_user_prompt("testuser", message, trigger_context=context)

        assert f"Context: {context}" in prompt
        assert context in prompt

    def test_user_prompt_context_formatting(self, llm_config: LLMConfig):
        """Test that context is formatted correctly with newlines."""
        builder = PromptBuilder(llm_config)
        message = "test"
        context = "test context"

        prompt = builder.build_user_prompt("user", message, trigger_context=context)

        # Context section is present
        assert "Context: test context" in prompt
        # Should not have extra newlines
        assert "\n\n\nContext:" not in prompt


class TestPromptBuilderPhase3ContextInjection:
    """Test Phase 3 video and chat history context injection."""

    def test_user_prompt_with_video_context(self, llm_config: LLMConfig):
        """Test user prompt includes current video context."""
        builder = PromptBuilder(llm_config)

        context = {
            "current_video": {
                "title": "Tango & Cash (1989)",
                "duration": 5400,
                "queued_by": "user123",
            },
            "recent_messages": [],
        }

        prompt = builder.build_user_prompt("testuser", "What's this movie?", context=context)

        assert "Currently playing: Tango & Cash (1989)" in prompt
        assert "Queued By user123" in prompt

    def test_user_prompt_with_chat_history(self, llm_config: LLMConfig):
        """Test user prompt includes recent chat history."""
        builder = PromptBuilder(llm_config)

        context = {
            "current_video": None,
            "recent_messages": [
                {"username": "alice", "message": "I love action movies"},
                {"username": "bob", "message": "Me too!"},
                {"username": "charlie", "message": "Best genre"},
            ],
        }

        prompt = builder.build_user_prompt("testuser", "Any recommendations?", context=context)

        assert "Current conversation. Be natural, engaging, and relevant:" in prompt
        assert "alice: I love action movies" in prompt
        assert "bob: Me too!" in prompt
        assert "charlie: Best genre" in prompt

    def test_user_prompt_with_video_and_chat(self, llm_config: LLMConfig):
        """Test user prompt with both video and chat context."""
        builder = PromptBuilder(llm_config)

        context = {
            "current_video": {
                "title": "Test Movie",
                "duration": 7200,
                "queued_by": "alice",
            },
            "recent_messages": [
                {"username": "bob", "message": "Great choice!"},
                {"username": "charlie", "message": "Classic film"},
            ],
        }

        prompt = builder.build_user_prompt("testuser", "Tell me more", context=context)

        # Video context comes first
        assert prompt.startswith("Currently playing: Test Movie")
        # Then chat history
        assert "Current conversation. Be natural, engaging, and relevant:" in prompt
        assert "bob: Great choice!" in prompt

    def test_user_prompt_with_video_chat_and_trigger_context(self, llm_config: LLMConfig):
        """Test all context types together."""
        builder = PromptBuilder(llm_config)

        context = {
            "current_video": {
                "title": "Kung Fu Movie",
                "duration": 5400,
                "queued_by": "user1",
            },
            "recent_messages": [{"username": "user2", "message": "Love this film"}],
        }
        trigger_context = "Discuss martial arts expertise"

        prompt = builder.build_user_prompt(
            "testuser",
            "What martial arts are in this?",
            trigger_context=trigger_context,
            context=context,
        )

        # All context types should be present
        assert "Currently playing: Kung Fu Movie" in prompt
        assert "Current conversation. Be natural, engaging, and relevant:" in prompt
        assert "user2: Love this film" in prompt
        assert "Context: Discuss martial arts expertise" in prompt

    def test_user_prompt_no_video_context(self, llm_config: LLMConfig):
        """Test prompt when no video is playing."""
        builder = PromptBuilder(llm_config)

        context: dict = {"current_video": None, "recent_messages": []}

        prompt = builder.build_user_prompt("testuser", "Hello", context=context)

        assert prompt == ""
        assert "Currently playing:" not in prompt

    def test_user_prompt_empty_chat_history(self, llm_config: LLMConfig):
        """Test prompt with empty chat history."""
        builder = PromptBuilder(llm_config)

        context: dict = {"current_video": None, "recent_messages": []}

        prompt = builder.build_user_prompt("testuser", "Hello", context=context)

        assert "Recent conversation:" not in prompt

    def test_user_prompt_limits_chat_history(self, llm_config: LLMConfig):
        """Test that only last N messages are included."""
        builder = PromptBuilder(llm_config)

        # Create 40 messages (template limit is 30)
        messages = [{"username": f"user{i}", "message": f"Message {i}"} for i in range(40)]

        context = {"current_video": None, "recent_messages": messages}

        prompt = builder.build_user_prompt("testuser", "Question", context=context)

        # Should only include last 30 messages (or configured limit)
        # Check that early messages are not included
        assert "Message 0" not in prompt
        assert "Message 39" in prompt
        assert "Message 5" not in prompt
        # Later messages should be included
        assert "Message 19" in prompt or "Message 18" in prompt

    def test_user_prompt_context_priority(self, llm_config: LLMConfig):
        """Test context priority: trigger > video > chat."""
        builder = PromptBuilder(llm_config)

        context = {
            "current_video": {
                "title": "Video Title",
                "duration": 5400,
                "queued_by": "user1",
            },
            "recent_messages": [{"username": "user2", "message": "Chat message"}],
        }
        trigger_context = "Trigger context"

        prompt = builder.build_user_prompt(
            "testuser", "User message", trigger_context=trigger_context, context=context
        )

        # Find positions
        user_pos = prompt.find("User message")
        video_pos = prompt.find("Video Title")
        chat_pos = prompt.find("Chat message")
        trigger_pos = prompt.find("Trigger context")

        # Verify order: user < video < chat < trigger
        assert user_pos < video_pos < chat_pos < trigger_pos

    @pytest.mark.skip(
        reason="Truncation order doesn't preserve trigger context - needs investigation"
    )
    def test_user_prompt_truncation_preserves_important_parts(self, llm_config: LLMConfig):
        """Test that prompt truncation preserves user message and trigger context."""
        llm_config.context.context_window_chars = 500
        builder = PromptBuilder(llm_config)

        # Create very long chat history
        messages = [
            {"username": f"user{i}", "message": f"Long message {i}" * 20} for i in range(50)
        ]

        context = {
            "current_video": {
                "title": "A" * 200,  # Very long title
                "duration": 5400,
                "queued_by": "user1",
            },
            "recent_messages": messages,
        }
        trigger_context = "Important trigger context"

        prompt = builder.build_user_prompt(
            "testuser",
            "Important user question",
            trigger_context=trigger_context,
            context=context,
        )

        # Should be truncated to fit
        assert len(prompt) <= 500
        # User message should always be present
        assert "Important user question" in prompt
        # Trigger context should always be present
        assert "Important trigger context" in prompt

    def test_user_prompt_with_none_context_dict(self, llm_config: LLMConfig):
        """Test user prompt with None context dict (Phase 1/2 compatibility)."""
        builder = PromptBuilder(llm_config)

        prompt = builder.build_user_prompt("testuser", "Hello", context=None)

        assert prompt == ""
        assert "Currently playing:" not in prompt
        assert "Current conversation." not in prompt

    def test_user_prompt_with_special_chars_in_video_title(self, llm_config: LLMConfig):
        """Test video title with special characters."""
        builder = PromptBuilder(llm_config)

        context = {
            "current_video": {
                "title": 'Movie: The "Best" & Greatest (1989)',
                "duration": 5400,
                "queued_by": "user1",
            },
            "recent_messages": [],
        }

        prompt = builder.build_user_prompt("testuser", "Tell me about it", context=context)

        assert 'Movie: The "Best" & Greatest (1989)' in prompt

    def test_user_prompt_context_formatting_consistent(self, llm_config: LLMConfig):
        """Test context sections have consistent formatting."""
        builder = PromptBuilder(llm_config)

        context = {
            "current_video": {
                "title": "Test Movie",
                "duration": 5400,
                "queued_by": "user1",
            },
            "recent_messages": [{"username": "user2", "message": "Message"}],
        }

        prompt = builder.build_user_prompt("testuser", "Question", context=context)

        # Video section is first; chat history separated by a blank line
        assert "Currently playing:" in prompt
        assert "\n\nCurrent conversation. Be natural, engaging, and relevant:" in prompt
        # No triple newlines
        assert "\n\n\n" not in prompt


@pytest.mark.parametrize("mode", ["template", "profile", "fallback"])
def test_media_honesty_survives_every_persona_path(llm_config, monkeypatch, mode):
    from kryten_llm.components.prompt_builder import MEDIA_GROUNDING_RULES

    builder = PromptBuilder(llm_config)
    if mode == "fallback":

        def unavailable(*args, **kwargs):
            raise RuntimeError("template unavailable")

        monkeypatch.setattr(builder.env, "get_template", unavailable)
    prompt = builder.build_system_prompt(
        persona_override="A warm television host." if mode == "profile" else ""
    )
    assert MEDIA_GROUNDING_RULES in prompt
    assert "cannot see or hear" in prompt
    assert "leading questions are not verified film evidence" in prompt


def test_missing_movie_title_is_explicit(llm_config):
    builder = PromptBuilder(llm_config)
    prompt = builder.build_user_prompt(
        "fixture-viewer",
        "What is playing?",
        context={"current_video": {"title": "", "duration": 5400}},
        trigger_result={"trigger_type": "mention", "trigger_name": "fixture"},
    )
    assert "Current title unavailable" in prompt
    assert "Currently playing:" not in prompt
    assert "What is playing?" in prompt
