import pytest

from prismatic.canonical import canonical_json, payload_hash


def test_key_order_and_separators():
    assert (
        canonical_json({"b": 1, "a": [2, {"d": 4, "c": 3}]})
        == '{"a":[2,{"c":3,"d":4}],"b":1}'
    )
    assert canonical_json({"a": 1, "b": 2}) == canonical_json({"b": 2, "a": 1})


@pytest.mark.parametrize(
    "bad", [{"x": 1.5}, {"x": float("nan")}, {"x": float("inf")}, {1: "a"}, {"x": b"y"}]
)
def test_float_and_bad_types_rejected(bad):
    with pytest.raises(ValueError):
        canonical_json(bad)


def test_hash_stable_and_sensitive():
    assert payload_hash({"a": 1}) == payload_hash({"a": 1})
    assert payload_hash({"a": 1}) != payload_hash({"a": 2})
