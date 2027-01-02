"""Preference-only matching neither invents ingredients nor certifies suitability."""

import pytest

from atlas_core.ingredient_check import MAX_TEXT, check_label


def test_a_mixed_language_label_flags_only_selected_exclusions():
    out = check_label("Ingrédients : farine, ŒUFS, melk, ansjovis; मशरूम", ["fish", "eggs", "mushrooms"])
    assert out == {
        "state": "review_matches",
        "languages": ["en", "nl", "fr", "hi", "ja", "de", "es", "it"],
        "matches": [
            {"category": "eggs", "terms": ["œufs"]},
            {"category": "fish", "terms": ["ansjovis"]},
            {"category": "mushrooms", "terms": ["मशरूम"]},
        ],
        "suitability_confirmed": False,
    }


@pytest.mark.parametrize("text", ["eggplant, milkweed, olive oil", "noodles from a label in another language: 水", "मशरूमवाला"])
def test_no_dictionary_match_does_not_confirm_suitability(text):
    out = check_label(text, ["eggs", "mushrooms", "dairy"])
    assert out["state"] == "no_supported_match"
    assert out["matches"] == [] and out["suitability_confirmed"] is False


def test_negation_and_precautionary_text_are_signals_not_confirmation():
    out = check_label("Egg-free recipe. Shared line may contain egg white.", ["eggs"])
    assert out["matches"] == [{"category": "eggs", "terms": ["egg", "egg white"]}]
    assert out["state"] == "review_matches" and out["suitability_confirmed"] is False


def test_unicode_normalizes_to_the_dictionary_and_handles_hyphenation():
    out = check_label("GE\u0301LATINE; EGG-WHITE", ["eggs", "meat"])
    assert out["matches"] == [{"category": "eggs", "terms": ["egg", "egg white"]}, {"category": "meat", "terms": ["gélatine"]}]


def test_japanese_label_supports_unspaced_ingredients_and_half_width_katakana():
    out = check_label("原材料：小麦粉、鶏卵入り、魚介エキス、ｾﾞﾗﾁﾝ、椎茸、乳成分", ["eggs", "fish", "meat", "mushrooms"])
    by_category = {row["category"]: row["terms"] for row in out["matches"]}
    assert "鶏卵" in by_category["eggs"]
    assert by_category["fish"] == ["魚介"]
    assert by_category["meat"] == ["ゼラチン"]
    assert by_category["mushrooms"] == ["椎茸"]
    assert "dairy" not in by_category
    assert out["suitability_confirmed"] is False


@pytest.mark.parametrize(
    ("text", "excluded"),
    [
        ("", ["eggs"]),
        ("x" * (MAX_TEXT + 1), ["eggs"]),
        ("eggs\0 eggs", ["eggs"]),
        ("ingredients", []),
        ("ingredients", ["eggs", "eggs"]),
        ("ingredients", ["not-a-category"]),
    ],
)
def test_invalid_inputs_are_refused_with_content_free_errors(text, excluded):
    with pytest.raises(ValueError, match=r"^invalid_(label|exclusions)$"):
        check_label(text, excluded)


def test_only_signed_owner_can_check_a_label_and_only_dictionary_terms_leave_the_route(tmp_path):
    import json

    from conftest import World
    from test_api import Harness

    world = World(tmp_path, [])
    owner = Harness(world)
    path = "/v1/health/ingredient-check"
    marker = "LABEL_SENTINEL_NOT_FOR_STORAGE"
    body = {"label": f"Meel, eieren, {marker}", "exclusions": ["eggs"]}
    status, payload = owner.json("POST", path, body, version="1.1")
    assert status == 200 and payload["matches"] == [{"category": "eggs", "terms": ["eieren"]}]
    assert payload["suitability_confirmed"] is False
    assert owner.json("POST", path, body, version="1.1", sign=False)[0] == 401
    assert Harness(world, owner=False).json("POST", path, body, version="1.1")[0] == 403
    assert owner.json("POST", path, body, version="1.0")[0] == 404
    status, refused = owner.json("POST", path, {**body, "exclusions": ["eggs", "eggs"]}, version="1.1")
    assert status == 400
    assert marker not in json.dumps((payload, refused, world.lines))
    assert world.store.conversations() == []


def test_german_spanish_and_italian_terms_are_selected_signals_not_a_suitability_claim():
    from atlas_core.contracts import validate

    reply = check_label(
        "HÜHNEREI; Milchpulver; puede contener anchoas; setas; carne suina; uova e formaggio",
        ["eggs", "fish", "meat", "mushrooms"],
    )
    assert reply["matches"] == [
        {"category": "eggs", "terms": ["hühnerei", "uova"]},
        {"category": "fish", "terms": ["anchoas"]},
        {"category": "meat", "terms": ["carne suina"]},
        {"category": "mushrooms", "terms": ["setas"]},
    ]
    assert reply["suitability_confirmed"] is False
    validate("IngredientCheckResponse", reply, "1.1")
    assert check_label("Milchpulver; leche; siero di latte", ["eggs"])["state"] == "no_supported_match"
