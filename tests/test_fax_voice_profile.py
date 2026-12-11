"""Behavioral constraints of the portable FaxHeadroom voice composition."""

import json
from pathlib import Path

import pytest

pytest.importorskip("kryten_personality")
from kryten_personality.composition import compile_composition, recover_facets
from kryten_personality.models import BotProfile
from kryten_personality.relationships import evaluate_relationships


def composition():
    root = Path(__file__).resolve().parents[1]
    profile = BotProfile.model_validate_json(
        (root / "presets/faxheadroom-v5-profile.json").read_text(encoding="utf-8")
    )
    return profile, compile_composition(profile.facetComposition)


def test_care_damps_showmanship_across_bundles():
    profile, resolved = composition()
    data = resolved.data
    assert len(data["activeFacetKeys"]) == 19
    assert len(resolved.relationships) == 14
    assert not [d for d in data["diagnostics"] if d["severity"] == "error"]
    result = evaluate_relationships(
        data["baselineVector"],
        {"empathic_attention": 0.1},
        resolved.relationships,
        data["activeFacetKeys"],
    )
    for key in (
        "salesmanship",
        "performer_vanity",
        "glitch_pressure",
        "associative_leap",
        "satirical_bite",
        "verbal_velocity",
    ):
        assert -0.03 <= result["deltas"][key] < 0
    assert result["cycleDetected"] is False
    assert all(rule.allowCascade is False for rule in resolved.relationships)


def test_optional_bundles_can_be_removed_and_voice_recovers():
    profile, resolved = composition()
    previous = dict(resolved.data["baselineVector"], salesmanship=0.95)
    quiet = {}
    for _ in range(5):
        delta, quiet = recover_facets(resolved.data, previous, {}, quiet)
        previous["salesmanship"] += delta.get("salesmanship", 0)
    assert 0.63 < previous["salesmanship"] < 0.95
    profile.facetComposition.packInstalls = profile.facetComposition.packInstalls[1:]
    # Remove overrides owned by the omitted pack as an editor does when uninstalling.
    for key in ("broadcast_bravado", "performer_vanity", "glitch_pressure", "verbal_velocity"):
        profile.facetComposition.directOverrides.baselineOverrides.pop(key, None)
    partial = compile_composition(profile.facetComposition)
    assert not [d for d in partial.data["diagnostics"] if d["severity"] == "error"]
    result = evaluate_relationships(
        partial.data["baselineVector"],
        {"empathic_attention": 0.1},
        partial.relationships,
        partial.data["activeFacetKeys"],
    )
    assert "glitch_pressure" not in result["deltas"]
    assert result["deltas"]["salesmanship"] < 0


def test_portable_bundle_matches_installed_revisions():
    profile, _ = composition()
    root = Path(__file__).resolve().parents[1]
    portable = json.loads(
        (root / "presets/faxheadroom-v5-facet-bundles.json").read_text(encoding="utf-8")
    )
    assert portable["format"] == "manicpixie-facet-pack-v1"
    for install, pack in zip(profile.facetComposition.packInstalls, portable["packs"], strict=True):
        assert install.definition.model_dump(exclude_none=True) == type(
            install.definition
        ).model_validate(pack).model_dump(exclude_none=True)
        assert install.installedVersion == pack["version"]


@pytest.mark.parametrize("incoming", [-0.1, 0.0, 0.1])
def test_rising_care_suppresses_glitch_impulses_before_calming(incoming):
    root = Path(__file__).resolve().parents[1]
    profile = BotProfile.model_validate_json(
        (root / "presets/faxheadroom-v6-profile.json").read_text(encoding="utf-8")
    )
    resolved = compile_composition(profile.facetComposition)
    assert len(resolved.relationships) == 15
    assert not [d for d in resolved.data["diagnostics"] if d["severity"] == "error"]
    changes = {"empathic_attention": 0.1, "glitch_pressure": incoming}
    result = evaluate_relationships(
        resolved.data["baselineVector"],
        changes,
        resolved.relationships,
        resolved.data["activeFacetKeys"],
    )
    assert incoming + result["deltas"].get("glitch_pressure", 0) == pytest.approx(-0.025)
    assert result["cycleDetected"] is False
    playful = evaluate_relationships(
        resolved.data["baselineVector"],
        {"glitch_pressure": 0.1},
        resolved.relationships,
        resolved.data["activeFacetKeys"],
    )
    assert playful["deltas"].get("glitch_pressure", 0) == 0
