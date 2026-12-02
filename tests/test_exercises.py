from __future__ import annotations

import pytest

from liftoff_mcp.exercises import build_exercise


def test_build_exercise_shape() -> None:
    payload = build_exercise(
        "  Pallof Press ",
        "WR",
        "Core",
        ["Core", "Obliques"],
        equipment=["Cable"],
        instructions="Stand side-on, press out and resist rotation.",
    )
    assert payload["name"] == "Pallof Press"
    assert payload["exerciseTypes"] == "WR"
    assert payload["muscle"] == "Core"
    assert payload["primaryMuscles"] == ["Core", "Obliques"]
    assert payload["secondaryMuscles"] == []
    assert payload["equipment"] == ["Cable"]
    assert payload["difficulty"] == "BEGINNER"
    assert payload["imageURI"] == ""
    assert payload["avatarURI"] == ""


def test_build_exercise_defaults() -> None:
    payload = build_exercise("Cat-Cow", "nd", "Core", ["Spine"])
    assert payload["exerciseTypes"] == "ND"
    assert payload["equipment"] == []
    assert payload["instructions"] == ""


def test_build_exercise_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="name"):
        build_exercise("", "ND", "Core", ["Spine"])
    with pytest.raises(ValueError, match="exercise_type"):
        build_exercise("X", "XX", "Core", ["Spine"])
    with pytest.raises(ValueError, match="muscle"):
        build_exercise("X", "ND", " ", ["Spine"])
    with pytest.raises(ValueError, match="primary_muscles"):
        build_exercise("X", "ND", "Core", [])
