from __future__ import annotations

from datetime import date

from liftoff_mcp.api import CREATE_POST
from liftoff_mcp.stack_sync import read_last_session, sync


class FakeAPI:
    def __init__(self, posts=None, exercises=None) -> None:
        self._posts = posts or []
        self._exercises = exercises or []
        self.mutations: list[tuple[str, object]] = []

    def posts(self):
        return self._posts

    def presets(self):
        return []

    def user_exercises(self):
        if self._exercises:
            return self._exercises
        return [{"id": "speed", "name": "Speed Training", "exerciseTypes": "ND"}]

    def mutate(self, procedure: str, value, **kwargs):
        self.mutations.append((procedure, value))
        return {"id": "new-post", **value}


def test_sync_previews_a_same_day_session() -> None:
    api = FakeAPI()
    result = sync(
        api,
        {"date": "2026-12-02T12:00:00Z", "set_count": 14},
        today=date(2026, 12, 2),
        time_zone="Europe/London",
    )
    assert result["status"] == "would_log"
    assert result["set_count"] == 14
    assert result["payload"]["exerciseData"][0]["exerciseId"] == "speed"
    assert api.mutations == []


def test_sync_skips_an_existing_marker() -> None:
    existing = {
        "id": "workout-1",
        "type": "WORKOUT",
        "startedAt": "2026-12-02T20:00:00Z",
        "exerciseData": [{"exerciseName": "Speed Training"}],
    }
    api = FakeAPI(posts=[existing])
    result = sync(
        api,
        {"date": "2026-12-02T12:00:00Z", "set_count": 14},
        today=date(2026, 12, 2),
    )
    assert result["status"] == "already_synced"
    assert result["workout_id"] == "workout-1"
    assert api.mutations == []


def test_sync_refuses_to_backdate_an_old_session() -> None:
    api = FakeAPI()
    result = sync(
        api,
        {"date": "2026-11-06T12:00:00Z", "set_count": 14},
        today=date(2026, 12, 2),
    )
    assert result["status"] == "stale"
    assert result["session_date"] == "2026-11-06"
    assert result["today"] == "2026-12-02"
    assert api.mutations == []


def test_sync_writes_only_with_confirm() -> None:
    api = FakeAPI()
    result = sync(
        api,
        {"date": "2026-12-02T12:00:00Z", "set_count": 14},
        today=date(2026, 12, 2),
        confirm=True,
        time_zone="Europe/London",
    )
    assert result["status"] == "logged"
    assert result["workout"]["id"] == "new-post"
    assert len(api.mutations) == 1
    procedure, payload = api.mutations[0]
    assert procedure == CREATE_POST
    assert payload["exerciseData"][0]["exerciseName"] == "Speed Training"


def test_sync_without_a_session_does_nothing() -> None:
    api = FakeAPI()
    result = sync(api, {"date": None, "set_count": 0}, today=date(2026, 12, 2))
    assert result["status"] == "no_session"
    assert api.mutations == []


def test_sync_rejects_an_unexpected_session_date() -> None:
    api = FakeAPI()
    result = sync(api, {"date": {"_seconds": 1}, "set_count": 4}, today=date(2026, 12, 2))
    assert result["status"] == "error"
    assert api.mutations == []


def test_read_last_session_runs_the_cli(tmp_path) -> None:
    script = tmp_path / "stack-system-mcp"
    script.write_text(
        "#!/bin/sh\nprintf '%s' '{\"date\": \"2026-12-02T12:00:00Z\", \"set_count\": 3}'\n"
    )
    script.chmod(0o755)
    assert read_last_session(script)["set_count"] == 3
