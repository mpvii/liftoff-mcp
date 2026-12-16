from __future__ import annotations

import pytest

from liftoff_mcp.catalog import Catalog, Exercise
from liftoff_mcp.routines import build_preset, find_preset, summarise_preset
from liftoff_mcp.workouts import parse_window, summarise_workout


def catalog() -> Catalog:
    return Catalog(
        [
            Exercise("bench_press_gymbros", "Bench Press", "WR"),
            Exercise("dips_gymbros", "Dips", "BR"),
            Exercise("golf_gymbros", "Golf", "ND"),
        ]
    )


def test_build_preset_shape() -> None:
    payload = build_preset(
        catalog(),
        "  Push  ",
        [
            {
                "exercise": "bench",
                "sets": [{"weight_kg": 80, "reps": 8}, {"weight_kg": 80, "reps": 8}],
            },
            {"exercise": "dips", "sets": [{"weight_kg": 10, "reps": 10, "type": "normal"}]},
        ],
    )
    assert payload["name"] == "Push"
    assert payload["isPublic"] is False
    assert len(payload["exerciseData"]) == 2
    first = payload["exerciseData"][0]
    assert first["exerciseId"] == "bench_press_gymbros"
    assert first["exerciseTypes"] == "WR"
    assert first["exerciseCuid"]
    assert first["superset"] is None
    assert first["setsData"][0]["inputOne"] == pytest.approx(176.369809748)
    assert first["setsData"][0]["inputTwo"] == 8
    assert [s["setIndex"] for s in first["setsData"]] == [0, 1]


def test_build_preset_passes_superset_through() -> None:
    payload = build_preset(
        catalog(),
        "Superset Push",
        [
            {
                "exercise": "bench",
                "superset": "  arm-pair  ",
                "sets": [{"weight_kg": 80, "reps": 8}],
            },
            {
                "exercise": "dips",
                "superset": "arm-pair",
                "sets": [{"weight_kg": 10, "reps": 10}],
            },
            {"exercise": "golf", "superset": None, "sets": [{"duration_s": 60}]},
        ],
    )
    first, second, third = payload["exerciseData"]
    assert first["superset"] == "arm-pair"
    assert second["superset"] == "arm-pair"
    assert third["superset"] is None
    assert summarise_preset(payload)["exercises"][0]["superset"] == "arm-pair"


def test_build_preset_rejects_invalid_superset() -> None:
    with pytest.raises(ValueError, match="superset must be a non-empty string"):
        build_preset(
            catalog(),
            "Bad Superset",
            [
                {
                    "exercise": "bench",
                    "superset": 1,
                    "sets": [{"weight_kg": 80, "reps": 8}],
                }
            ],
        )
    with pytest.raises(ValueError, match="superset must not be blank"):
        build_preset(
            catalog(),
            "Blank Superset",
            [
                {
                    "exercise": "bench",
                    "superset": "   ",
                    "sets": [{"weight_kg": 80, "reps": 8}],
                }
            ],
        )


def test_build_preset_rejects_empty() -> None:
    with pytest.raises(ValueError, match="name"):
        build_preset(catalog(), " ", [{"exercise": "bench", "sets": [{"weight_kg": 1, "reps": 1}]}])
    with pytest.raises(ValueError, match="exercise"):
        build_preset(catalog(), "Push", [])


def test_summarise_decodes_kilograms() -> None:
    preset = {
        "id": "p1",
        "name": "Push",
        "isPublic": False,
        "exerciseData": [
            {
                "exerciseName": "Bench Press",
                "exerciseId": "bench_press_gymbros",
                "exerciseTypes": "WR",
                "superset": "push-pair",
                "setsData": [
                    {
                        "setIndex": 0,
                        "setType": "normal",
                        "inputOne": 220.462262185,
                        "inputTwo": 5,
                    }
                ],
            }
        ],
    }
    summary = summarise_preset(preset)
    assert summary["exercise_count"] == 1
    assert summary["set_count"] == 1
    assert summary["exercises"][0]["superset"] == "push-pair"
    assert summary["exercises"][0]["sets"][0]["weight_kg"] == pytest.approx(100)
    assert summary["exercises"][0]["sets"][0]["reps"] == 5


def test_find_preset_by_name_and_id() -> None:
    presets = [{"id": "a", "name": "Legs"}, {"id": "b", "name": "Push"}]
    assert find_preset(presets, "legs")["id"] == "a"
    assert find_preset(presets, "b")["id"] == "b"
    with pytest.raises(ValueError, match="No routine"):
        find_preset(presets, "Pull")


def test_parse_window_relative_and_absolute() -> None:
    from datetime import datetime, timedelta

    today = datetime.now().date()
    assert parse_window("today") == today
    assert parse_window("7d") == today - timedelta(days=7)
    assert parse_window("2025-01-01").isoformat() == "2025-01-01"
    with pytest.raises(ValueError):
        parse_window("soon")


def test_summarise_workout_in_kilograms() -> None:
    post = {
        "id": "w1",
        "startedAt": "2026-06-11T10:12:08.486Z",
        "bodyweight": "167.6",
        "sessionDuration": "00 hours 00 minutes 14 seconds",
        "exerciseData": [
            {
                "exerciseName": "Bench Press",
                "exerciseId": "bench_press_gymbros",
                "exerciseTypes": "WR",
                "setsData": [{"setType": "normal", "inputOne": 220.462262185, "inputTwo": 5}],
            }
        ],
    }
    summary = summarise_workout(post)
    assert summary["bodyweight_kg"] == pytest.approx(76.02, abs=0.01)
    assert summary["volume_kg"] == pytest.approx(500)
    assert summary["exercises"][0]["sets"][0]["weight_kg"] == pytest.approx(100)
