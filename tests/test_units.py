from __future__ import annotations

import pytest

from liftoff_mcp.units import (
    code,
    encode_set,
    kg_to_lb,
    lb_to_kg,
    new_cuid,
)


def test_pound_kilogram_round_trip() -> None:
    assert kg_to_lb(100) == pytest.approx(220.462262185)
    assert lb_to_kg(220.462262185) == pytest.approx(100)
    assert lb_to_kg(167.6) == pytest.approx(76.02, abs=0.01)


def test_exercise_type_codes_and_labels() -> None:
    assert code("WR") == "WR"
    assert code("Weight & Reps") == "WR"
    assert code("Assisted") == "AB"
    assert code("Bodyweight & Reps") == "BR"
    assert code("Distance & Duration") == "DD"
    assert code("something new") == "WR"
    assert code(None) == "WR"


def test_encode_weight_set_uses_pounds() -> None:
    one, two = encode_set("WR", {"weight_kg": 100, "reps": 5})
    assert one == pytest.approx(220.462262185)
    assert two == 5

    one, two = encode_set("WR", {"weight_lb": 220.462262185, "reps": 5})
    assert one == pytest.approx(220.462262185)


def test_encode_rejects_missing_weight_or_reps() -> None:
    with pytest.raises(ValueError, match="weight_kg"):
        encode_set("WR", {"reps": 5})
    with pytest.raises(ValueError, match="reps"):
        encode_set("WR", {"weight_kg": 80})


def test_encode_cardio_and_hold() -> None:
    assert encode_set("ND", {"duration_s": 600}) == (0.0, 600.0)
    assert encode_set("DD", {"distance_km": 5, "duration_s": 1800}) == (5.0, 1800.0)


def test_raw_passthrough() -> None:
    assert encode_set("WR", {"input_one": 135, "input_two": 3}) == (135.0, 3.0)


def test_cuid_shape() -> None:
    first, second = new_cuid(), new_cuid()
    assert len(first) == 25
    assert first.startswith("c")
    assert first.isalnum() and first.islower()
    assert first != second
