from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from kryten import ChatMessageEvent

from kryten_llm.components.live_fact_recording import LiveFactRecorder
from kryten_llm.components.memory.extractor import ExtractedFact
from kryten_llm.models.config import LiveFactRecordingConfig


def setup():
    provider = {"name": "local", "type": "openai_compatible", "base_url": "http://localhost:1234/v1",
                "api_key": "fixture", "model": "fixture"}
    model = {"providers": {"local": provider}}
    config = LiveFactRecordingConfig(
        ignored_speakers=["FaxyBrown", "VHSOracle", "ZcoinBank"],
        extractor={"type": "llm", "llm": model, "grounded": {"verifier": model},
                   "attribution": {"min_confidence": .8}},
    )
    store = SimpleNamespace(epoch=AsyncMock(return_value=2), admit=AsyncMock(return_value=True))
    registered = AsyncMock(return_value=True)
    blocked = AsyncMock(return_value=False)
    recorder = LiveFactRecorder(config, store, "test-room", "FaxHeadroom", registered, blocked)
    return recorder, store, registered, blocked


def line(user, text):
    return ChatMessageEvent(
        username=user, message=text, timestamp=datetime.now(timezone.utc),
        rank=1, domain="example.test", channel="test-room", correlation_id="fixture",
    )


def test_input_skips_bot_aliases_commands_and_entire_movie_quotes():
    recorder, _, _, _ = setup()
    for user in ("faxybrown", "VHSORACLE", "ZcoinBank", "FaxHeadroom"):
        recorder.offer(line(user, "I collect film posters."), user)
    for text in (
        "heist join", "join 30", '"I collect film posters" lol',
        "I just made pizza for tonight.",
        "The villain says that I own the moon. I wrote that as alternate dialogue.",
    ):
        recorder.offer(line("Sam", text), text)
    assert recorder.queue.empty()
    recorder.offer(line("Sam", "I collect restored film posters."), "kept")
    assert recorder.queue.get_nowait()[0] == "kept"


async def test_automatic_write_requires_verified_same_speaker_and_exact_quote():
    recorder, store, _, blocked = setup()
    quote = "collect restored film posters"
    item = line("Sam", "I collect restored film posters.")
    result = SimpleNamespace(facts=[
        ExtractedFact("Someone", "habit", "Collects film posters", .95, .5, {"message_id": "x", "quote": quote}),
        ExtractedFact("Sam", "habit", "Collects original posters", .95, .5, {"message_id": "x", "quote": "invented"}),
        ExtractedFact("Sam", "habit", "Collects film posters", .2, .5, {"message_id": "x", "quote": quote}),
        ExtractedFact("Sam", "habit", "Collects restored film posters", .95, .5, {"message_id": "x", "quote": quote}),
    ])
    recorder.extractor = SimpleNamespace(analyze=AsyncMock(return_value=result))
    await recorder._record([("x", item)])
    recorder.extractor.analyze.assert_awaited_once()
    assert recorder.extractor.analyze.call_args.kwargs == {"verify_all": True}
    store.admit.assert_awaited_once()
    args = store.admit.call_args.args
    assert args[0] == "test-room" and args[3] == "Sam: Collects restored film posters"
    assert args[4][0].quote == quote and args[5] == {"Sam": 2}

    store.admit.reset_mock()
    blocked.side_effect = [False, True]
    await recorder._record([("x", item)])
    store.admit.assert_not_awaited()


async def test_transient_update_cannot_support_fact_in_mixed_message():
    recorder, store, _, _ = setup()
    message = line("Sam", "I just made pizza for tonight. I always prefer tea.")
    recorder.offer(message, "mixed")
    batch = [recorder.queue.get_nowait()]
    assert batch == [("mixed", message)]
    recorder.extractor = SimpleNamespace(analyze=AsyncMock(return_value=SimpleNamespace(facts=[
        ExtractedFact("Sam", "habit", "Makes pizza", .95, .5,
                      {"message_id": "mixed", "quote": "I just made pizza for tonight."}),
        ExtractedFact("Sam", "preference", "Prefers tea", .95, .5,
                      {"message_id": "mixed", "quote": "I always prefer tea."}),
    ])))
    await recorder._record(batch)
    store.admit.assert_awaited_once()
    assert store.admit.call_args.args[4][0].quote == "I always prefer tea."
