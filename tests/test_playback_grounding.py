import pytest

from kryten_llm.components.playback_grounding import current_media_query, playback_snapshot


@pytest.mark.parametrize(
    "raw,title,year",
    [
        (
            "RiffTrax Presents: Presents: Presents: Dancin': It's on! (2015)",
            "Dancin': It's on!",
            2015,
        ),
        ("The Thing (1982).mkv", "The Thing", 1982),
        ("1917 (2019)", "1917", 2019),
        ("Airplane!", "Airplane!", None),
    ],
)
def test_title_and_year_survive_display_wrappers(raw, title, year):
    value = playback_snapshot({"title": raw})
    assert value["title"] == title and value["year"] == year
    assert "Presents: Presents:" not in value["display_title"]


@pytest.mark.parametrize(
    "value", [None, {}, {"title": ""}, {"title": "Unknown"}, {"title": "(2015)"}]
)
def test_year_alone_never_becomes_a_title(value):
    assert playback_snapshot(value) is None


def test_playback_reference_is_distinct_from_dialogue_pronouns():
    assert current_media_query("Who directed this movie?")
    assert current_media_query("What are we watching?")
    assert not current_media_query("Who directed it?")
