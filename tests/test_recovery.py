from __future__ import annotations

from datetime import UTC, datetime, timedelta

from liftoff_mcp.recovery import muscle_status_report
from liftoff_mcp.workouts import summarise_workout


class FakeAPI:
    def __init__(self, posts, exercises=None) -> None:
        self._posts = posts
        self._exercises = exercises or []

    def posts(self):
        return self._posts

    def query(self, procedure, value=None):
        assert procedure == "fitnessService.fetchUserExercises"
        return self._exercises


NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _post(post_id: str, started: datetime, exercises, *, media=None):
    return {
        "id": post_id,
        "type": "WORKOUT",
        "startedAt": started.isoformat().replace("+00:00", "Z"),
        "exerciseData": exercises,
        "PostMedia": media or [],
    }


def _exercise(name: str, exercise_id: str, exercise_type: str, sets: int):
    return {
        "exerciseName": name,
        "exerciseId": exercise_id,
        "exerciseTypes": exercise_type,
        "setsData": [{"setType": "normal", "inputOne": 100.0, "inputTwo": 5}] * sets,
    }


def test_recovery_status_derived_from_history() -> None:
    posts = [
        _post(
            "p1",
            NOW - timedelta(hours=20),
            [
                _exercise("Bench Press", "bench_press_gymbros", "WR", 4),
                _exercise("Football", "football_gymbros", "ND", 1),
            ],
            media=[{"type": "bodygraph", "uri": "https://example.test/bodygraph.png"}],
        ),
        _post(
            "p2",
            NOW - timedelta(hours=70),
            [_exercise("Deadlift", "deadlift_gymbros", "WR", 3)],
        ),
        _post(
            "p3",
            NOW - timedelta(days=40),
            [_exercise("Seated Calf Raise", "seated_calf_raise_gymbros", "WR", 3)],
        ),
    ]
    report = muscle_status_report(FakeAPI(posts), now=NOW)

    assert report["source"] == "derived"
    by_muscle = {row["muscle"]: row for row in report["muscles"]}

    # Bench hit at -20h: chest is recovering, triceps (secondary, 2 credited sets) too.
    assert by_muscle["Upper Chest"]["status"] == "recovering"
    assert by_muscle["Upper Chest"]["hours_since"] == 20.0
    assert by_muscle["Upper Chest"]["recovery_hours"] == 48
    assert by_muscle["Triceps"]["last_session_sets"] == 2.0
    assert by_muscle["Triceps"]["status"] == "recovering"

    # Deadlift at -70h: legs inside their 72h window; forearms (36h) already ready.
    assert by_muscle["Hamstrings"]["status"] == "recovering"
    assert by_muscle["Hamstrings"]["recovery_hours"] == 72
    assert by_muscle["Forearms"]["status"] == "ready"

    # Calves last trained 40 days ago -> untrained.
    assert by_muscle["Calves"]["status"] == "untrained"

    assert [row["muscle"] for row in report["recovering"]]
    assert "Upper Chest" in [row["muscle"] for row in report["recovering"]]
    assert "Hamstrings" in [row["muscle"] for row in report["recovering"]]
    assert "Forearms" in [row["muscle"] for row in report["ready"]]
    assert "Calves" in [row["muscle"] for row in report["untrained"]]

    # Non-load (ND) work is not credited and not reported as unmapped.
    assert "Football" not in report["unmapped_exercises"]
    assert report["latest_workout"]["date"] == (NOW - timedelta(hours=20)).date().isoformat()
    assert report["latest_workout"]["bodygraph_url"] == "https://example.test/bodygraph.png"


def test_recovery_uses_custom_exercise_muscles_and_flags_unknown() -> None:
    posts = [
        _post(
            "p1",
            NOW - timedelta(hours=5),
            [
                _exercise("Med Ball Slam", "custom_med_ball_slam", "WR", 5),
                _exercise("Mystery Machine", "mystery_machine_gymbros", "WR", 3),
            ],
        )
    ]
    custom = [
        {
            "id": "custom_med_ball_slam",
            "name": "Med Ball Slam",
            "muscle": "Full Body",
            "primaryMuscles": ["Core", "Lats", "Shoulders"],
            "secondaryMuscles": [],
        }
    ]
    report = muscle_status_report(FakeAPI(posts, custom), now=NOW)
    by_muscle = {row["muscle"]: row for row in report["muscles"]}
    assert by_muscle["Lats"]["status"] == "recovering"
    assert by_muscle["Core"]["status"] == "recovering"
    assert report["unmapped_exercises"] == {"mystery_machine_gymbros": "Mystery Machine"}


def test_recovery_rejects_bad_window() -> None:
    import pytest

    with pytest.raises(ValueError, match="days"):
        muscle_status_report(FakeAPI([]), days=0)


def test_summarise_workout_includes_bodygraph_url() -> None:
    post = _post(
        "p1",
        NOW,
        [_exercise("Bench Press", "bench_press_gymbros", "WR", 1)],
        media=[{"type": "bodygraph", "uri": "https://example.test/bg.png"}],
    )
    assert summarise_workout(post)["bodygraph_url"] == "https://example.test/bg.png"
