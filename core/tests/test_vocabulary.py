"""Owner-editable word lists (owner rule, 22 Dec 2026): domain content lives in data files, and each list keeps its declared shape and size."""

import pytest

from atlas_core import vocabulary

EXPECTED = {
    "ingredient_terms": ("dict_tuples", 5),
    "ingredient_japanese": ("dict_tuples", 5),
    "ingredient_additional_european": ("dict_tuples", 5),
    "ingredient_languages": ("tuple", 8),
    "answer_filler": ("frozenset", 44),
    "answer_phrase_fillers": ("frozenset", 10),
    "answer_declared_units": ("dict", 11),
    "answer_state_spellings": ("dict", 28),
    "answer_record_date_labels": ("dict", 27),
    "answer_structural_words": ("frozenset", 15),
    "answer_numeric_syntax": ("frozenset", 11),
    "booking_currencies": ("frozenset", 12),
    "english_months": ("tuple", 12),
}
TYPES = {"tuple": tuple, "frozenset": frozenset, "dict": dict, "dict_tuples": dict}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_each_list_loads_in_its_declared_shape_and_size(name):
    shape, size = EXPECTED[name]
    value = vocabulary.load(name, shape)
    assert isinstance(value, TYPES[shape]) and len(value) == size


def test_an_unknown_shape_is_refused():
    with pytest.raises(ValueError, match="unknown vocabulary shape"):
        vocabulary.load("english_months", "list_of_everything")


def test_a_missing_list_is_an_error_not_an_empty_default():
    with pytest.raises(FileNotFoundError):
        vocabulary.load("no_such_list", "tuple")
