"""Conversation fixtures retain assistant context without comparison-arm leakage."""

import pytest

pytest.importorskip("kryten_personality")
from tests.eval.fax_evolution_trial import conversation_window


def test_comparison_histories_keep_their_own_bot_replies():
    baseline = [{"username": "FaxHeadroom", "message": "A baseline-only joke."}]
    guided = [{"username": "FaxHeadroom", "message": "A guided-only joke."}]
    left = conversation_window(baseline, "Ada", "Please try another joke.")
    right = conversation_window(guided, "Ada", "Please try another joke.")
    assert left[0]["message"] == "A baseline-only joke."
    assert right[0]["message"] == "A guided-only joke."
    assert left[-1] == right[-1] == {"username": "Ada", "message": "Please try another joke."}
    left[0]["message"] = "Changed in a later turn"
    assert baseline[0]["message"] == "A baseline-only joke."
    assert len(baseline) == len(guided) == 1


def test_long_window_keeps_recent_assistant_context_and_latest_request():
    history = [
        {"username": "FaxHeadroom" if i % 2 else "Ada", "message": str(i)} for i in range(60)
    ]
    window = conversation_window(history, "Bo", "What about my question?")
    assert len(window) == 30
    assert window[0]["message"] == "31"
    assert window[-2] == history[-1]
    assert window[-1] == {"username": "Bo", "message": "What about my question?"}
    assert len(history) == 60
