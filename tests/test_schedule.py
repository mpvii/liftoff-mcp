from __future__ import annotations

import pytest

from liftoff_mcp import schedule


class FakeAPI:
    def __init__(self, *, query_result=None, mutate_result=None) -> None:
        self.query_result = query_result
        self.mutate_result = mutate_result
        self.queries: list[tuple[str, object]] = []
        self.mutations: list[tuple[str, object]] = []

    def query(self, procedure: str, value=None):
        self.queries.append((procedure, value))
        return self.query_result

    def mutate(self, procedure: str, value):
        self.mutations.append((procedure, value))
        return self.mutate_result


def test_check_date() -> None:
    assert schedule.check_date("2026-12-07") == "2026-12-07"
    with pytest.raises(ValueError, match="yyyy-MM-dd"):
        schedule.check_date("07/12/2026")


def test_week_schedule_latest_per_day_wins() -> None:
    api = FakeAPI(
        query_result=[
            {"dayIndex": 1, "dayType": "REST", "reminderOffsetMinutes": 540},
            {"dayIndex": 1, "dayType": "USER_PRESET", "metadata": {"userPresetId": "p1"}},
            {"dayIndex": 2, "dayType": "GENERATED_WORKOUT"},
        ]
    )
    week = schedule.week_schedule(api)
    assert week["count"] == 7
    monday = week["days"][1]
    assert monday["type"] == "USER_PRESET"
    assert monday["routine_id"] == "p1"
    assert week["days"][2]["type"] == "GENERATED_WORKOUT"
    assert week["days"][0]["type"] == "REST"


def test_build_week_payload() -> None:
    payload = schedule.build_week_payload(
        [
            {"day_index": 1, "type": "USER_PRESET", "routine_id": "p1"},
            {"day_index": 4, "type": "REST"},
        ],
        "Europe/London",
    )
    assert payload["timeZone"] == "Europe/London"
    assert payload["scheduleData"][0] == {
        "dayIndex": 1,
        "dayType": "USER_PRESET",
        "reminderOffsetMinutes": 540,
        "metadata": {"userPresetId": "p1"},
    }
    assert payload["scheduleData"][1]["dayType"] == "REST"
    assert "metadata" not in payload["scheduleData"][1]


def test_build_week_payload_validation() -> None:
    with pytest.raises(ValueError, match="day_index"):
        schedule.build_week_payload([{"day_index": 9, "type": "REST"}])
    with pytest.raises(ValueError, match="day type"):
        schedule.build_week_payload([{"day_index": 1, "type": "GYM"}])
    with pytest.raises(ValueError, match="routine_id"):
        schedule.build_week_payload([{"day_index": 1, "type": "USER_PRESET"}])
    with pytest.raises(ValueError, match="at least one"):
        schedule.build_week_payload([])


def test_list_scheduled_groups_by_day() -> None:
    api = FakeAPI(
        query_result=[
            {"id": "a", "date": "2026-12-07T00:00:00.000Z", "type": "PRESET",
             "routineName": "Full Body A", "userPresetId": "p1"},
            {"id": "b", "date": "2026-12-07T00:00:00.000Z", "type": "PRESET",
             "routineName": "Full Body B", "userPresetId": "p2"},
            {"id": "c", "date": "2026-12-08T00:00:00.000Z", "type": "PRESET",
             "routineName": "Full Body C", "userPresetId": "p3"},
        ]
    )
    result = schedule.list_scheduled(api, "2026-12-07", "2026-12-14")
    assert result["count"] == 3
    assert [d["date"] for d in result["days"]] == ["2026-12-07", "2026-12-08"]
    assert len(result["days"][0]["workouts"]) == 2
    assert result["days"][0]["workouts"][0]["name"] == "Full Body A"
    with pytest.raises(ValueError, match="before"):
        schedule.list_scheduled(api, "2026-12-14", "2026-12-07")


def test_build_plan_payload_converts_minutes_and_validates() -> None:
    payload = schedule.build_plan_payload(
        goal="build_muscle",
        styles=["bodybuilding"],
        available_days=[1, 2, 3],
        workouts_per_week=3,
        focus_muscles=["legs"],
        equipment=["DUMBBELL"],
        workout_duration_minutes=60,
    )
    assert payload["workoutDuration"] == 3600
    assert payload["workoutSplit"] is None
    assert payload["loadInventory"] == {"version": 1}

    with pytest.raises(ValueError, match="goal"):
        schedule.build_plan_payload(
            goal="NOPE", styles=["BODYBUILDING"], available_days=[1],
            workouts_per_week=1, focus_muscles=[], equipment=[],
            workout_duration_minutes=60,
        )
    with pytest.raises(ValueError, match="at least 10"):
        schedule.build_plan_payload(
            goal="BUILD_MUSCLE", styles=["BODYBUILDING"], available_days=[1],
            workouts_per_week=1, focus_muscles=[], equipment=[],
            workout_duration_minutes=5,
        )


def test_build_update_payload() -> None:
    payload = schedule.build_update_payload(
        "sw1", removed=[{"sectionIndex": 0, "exerciseIndex": 1}]
    )
    assert payload == {
        "scheduledWorkoutId": "sw1",
        "unit": "kg",
        "removed": [{"sectionIndex": 0, "exerciseIndex": 1}],
        "swapped": [],
        "edits": [],
        "added": [],
    }
