from __future__ import annotations

import pytest

from liftoff_mcp.catalog import AmbiguousExercise, Catalog, Exercise, UnknownExercise


def catalog() -> Catalog:
    return Catalog(
        [
            Exercise("bench_press_gymbros", "Bench Press", "WR"),
            Exercise("incline_db_bench_gymbros", "Incline Dumbbell Bench Press", "WR"),
            Exercise("squat_gymbros", "Squat", "WR"),
            Exercise("goblet_squat_gymbros", "Goblet Squat", "WR"),
            Exercise("dips_gymbros", "Dips", "BR"),
            Exercise("leg_press_gymbros", "Leg Press", "WR"),
            Exercise("leg_extension_gymbros", "Leg Extension", "WR"),
            Exercise("golf_gymbros", "Golf", "ND"),
        ]
    )


def test_exact_match_wins() -> None:
    assert catalog().resolve("Bench Press").exercise_id == "bench_press_gymbros"
    assert catalog().resolve("bench press").exercise_id == "bench_press_gymbros"


def test_word_prefix_search() -> None:
    names = [e.name for e in catalog().search("bench")]
    assert names[0] == "Bench Press"
    assert "Incline Dumbbell Bench Press" in names


def test_short_name_does_not_silently_pick_one_of_many() -> None:
    with pytest.raises(AmbiguousExercise):
        catalog().resolve("leg")


def test_unknown_name_lists_nothing_but_fails() -> None:
    with pytest.raises(UnknownExercise):
        catalog().resolve("zzzzz")


def test_unique_suggestion_is_used() -> None:
    assert catalog().resolve("incline dumbbell").exercise_id == "incline_db_bench_gymbros"


def test_by_id_and_dedupe() -> None:
    dup = Catalog([Exercise("x", "X", "WR"), Exercise("x", "X", "WR")])
    assert len(dup.entries) == 1
    assert dup.by_id("x") is not None
