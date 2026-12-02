from __future__ import annotations

from datetime import UTC, date

import pytest

from liftoff_mcp import workouts
from liftoff_mcp.api import CREATE_POST
from liftoff_mcp.catalog import Exercise
from liftoff_mcp.completed import (
    build_completed_post,
    create_completed,
    find_completed,
    human_duration,
    local_timezone_name,
)


class FakeAPI:
    def __init__(self, result=None) -> None:
        self.result = result if result is not None else {"id": "post-1"}
        self.mutations: list[tuple[str, object]] = []

    def mutate(self, procedure: str, value, **kwargs):
        self.mutations.append((procedure, value))
        return self.result


def test_human_duration() -> None:
    assert human_duration(15) == "00 hours 00 minutes 15 seconds"
    assert human_duration(3661) == "01 hours 01 minutes 01 seconds"
    assert human_duration(-1) == "00 hours 00 minutes 00 seconds"


def test_build_completed_post_no_data_marker() -> None:
    payload = build_completed_post(
        Exercise("speed", "Speed Training", "ND"),
        time_zone="Europe/London",
    )
    assert payload == {
        "content": "",
        "sessionDuration": "00 hours 00 minutes 15 seconds",
        "sessionNotes": "",
        "public": False,
        "tags": [],
        "timeZone": "Europe/London",
        "exerciseData": [
            {
                "exerciseIndex": 0,
                "exerciseName": "Speed Training",
                "exerciseId": "speed",
                "exerciseTypes": "ND",
                "setsData": [
                    {"setIndex": 0, "setType": "normal", "inputOne": 0.0, "inputTwo": 900.0}
                ],
            }
        ],
    }


def test_build_completed_post_weighted_set() -> None:
    payload = build_completed_post(
        Exercise("bench", "Bench Press", "WR"),
        [{"weight_kg": 80, "reps": 5}, {"weight_kg": 80, "reps": 5, "type": "warmup"}],
        session_duration_s=120,
        content="Push",
        notes="felt good",
        public=True,
        tags=["strength"],
        time_zone="UTC",
    )
    exercise = payload["exerciseData"][0]
    assert exercise["exerciseTypes"] == "WR"
    assert exercise["setsData"][0]["inputOne"] == pytest.approx(176.369809748)
    assert exercise["setsData"][0]["inputTwo"] == 5
    assert exercise["setsData"][1]["setType"] == "warmup"
    assert payload["sessionDuration"] == "00 hours 02 minutes 00 seconds"
    assert payload["public"] is True
    assert payload["tags"] == ["strength"]


def test_build_completed_post_needs_sets_for_weighted() -> None:
    with pytest.raises(ValueError, match="at least one set"):
        build_completed_post(Exercise("bench", "Bench Press", "WR"))


def test_build_completed_post_rejects_unknown_set_type() -> None:
    with pytest.raises(ValueError, match="Unknown set type"):
        build_completed_post(
            Exercise("speed", "Speed Training", "ND"),
            [{"duration_s": 900, "type": "sideways"}],
        )


def test_local_timezone_name_is_iana_or_utc() -> None:
    zone = local_timezone_name()
    assert zone == "UTC" or "/" in zone


def test_create_completed_uses_post_create() -> None:
    api = FakeAPI({"post": {"id": "post-2"}})
    result = create_completed(api, {"content": ""})
    assert result == {"id": "post-2"}
    assert api.mutations == [(CREATE_POST, {"content": ""})]


def test_find_completed_matches_date_and_exercise(monkeypatch) -> None:
    monkeypatch.setattr(workouts, "local_zone", lambda: UTC)
    posts = [
        {"id": "a", "type": "WORKOUT", "startedAt": "2026-12-01T12:00:00Z",
         "exerciseData": [{"exerciseName": "Speed Training"}]},
        {"id": "b", "type": "WORKOUT", "startedAt": "2026-12-02T12:00:00Z",
         "exerciseData": [{"exerciseName": "Bench Press"}]},
        {"id": "c", "type": "WORKOUT", "startedAt": "2026-12-02T12:00:00Z",
         "exerciseData": [{"exerciseName": "Speed Training"}]},
    ]
    found = find_completed(posts, date(2026, 12, 2), "Speed Training")
    assert found is not None
    assert found["id"] == "c"
    assert find_completed(posts, date(2026, 12, 3), "Speed Training") is None
