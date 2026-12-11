"""Media chat input exclusions for long-term memory."""

import re
from html import unescape


def is_game_command(message: str) -> bool:
    """Match short participation commands without swallowing ordinary join prose."""
    words = message.strip().casefold().split()
    if not words:
        return False
    if words[0] == "!race":
        return True
    if words in (["heist", "join"], ["!heist", "join"]):
        return True
    return words[0] in ("join", "!join") and (
        len(words) == 1 or (len(words) == 2 and words[1].isdigit())
    )


_QUOTE_ENDS = {
    '"': '"',
    "'": "'",
    "“": "”",
    "‘": "’",
    "«": "»",
    "‹": "›",
    "「": "」",
    "『": "』",
}
_QUOTE_DECORATION = re.compile(
    r"[\s.,!?;:/…—–-]+|#\S+|"
    r"\b(?:lol+|lmao+|rofl|(?:ha){2,}|(?:he){2,})\b|"
    r"\((?:laughs?|laughing|sighs?|gasps?|whispers?|shouts?)\)|"
    r"\*(?:laughs?|laughing|sighs?|gasps?|whispers?|shouts?)\*|"
    r"[\ufe0e\ufe0f\u200d\U0001f300-\U0001faff]",
    re.IGNORECASE,
)
_FORMATTING_TAG = re.compile(r"</?(?:a|b|br|em|font|i|s|span|strong|u)(?=[\s/>])[^>]*>", re.I)


def is_quoted_dialogue(message: str) -> bool:
    """Match complete quoted fragments surrounded by chat reactions or formatting."""
    if not any(mark in message for mark in ("'", '"', "“", "‘", "«", "‹", "「", "『", "&")):
        return False
    text = _FORMATTING_TAG.sub("", unescape(message)).strip()
    position = 0
    found_quote = False
    while position < len(text):
        decoration = _QUOTE_DECORATION.match(text, position)
        if decoration:
            position = decoration.end()
            continue
        closer = _QUOTE_ENDS.get(text[position])
        if closer is None:
            return False
        position += 1
        while position < len(text):
            if text[position] == "\\" and position + 1 < len(text):
                position += 2
                continue
            if text[position] == closer:
                # A contraction inside single quotes is part of the dialogue.
                apostrophe = (
                    closer in ("'", "’")
                    and position + 1 < len(text)
                    and text[position - 1].isalnum()
                    and text[position + 1].isalnum()
                )
                if not apostrophe:
                    break
            position += 1
        else:
            return False
        position += 1
        found_quote = True
    return found_quote


def is_fact_input_noise(message: str) -> bool:
    """Apply channel input exclusions before building fact prompts."""
    return is_game_command(message) or is_quoted_dialogue(message)
