"""Log a completed workout through ``post.create``.

The app's completed-workout post is a normal ``post`` with one or more
exercises and sets. The endpoint timestamps the post itself, so this module
logs at the current time; it cannot backdate a session. The marker the Stack
sync writes is a single ``No Data`` exercise, matching the manual entry the
user already keeps.
"""

from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .api import CREATE_POST, LiftoffAPI
from .catalog import Exercise
from .units import SET_TYPES, encode_set
from .workouts import matches_exercise, workout_date


def local_timezone_name() -> str:
    """An IANA zone name for the API's ``timeZone`` field.

    ``/etc/localtime`` is a symlink to the zoneinfo file on macOS and most
    Linuxes. ``TZ`` wins when set; UTC is the safe fallback.
    """
    if zone := os.environ.get("TZ"):
        return zone
    try:
        target = str(Path("/etc/localtime").resolve())
    except OSError:
        return "UTC"
    marker = "/zoneinfo/"
    if marker in target:
        return target.split(marker, 1)[1]
    return "UTC"


def human_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d} hours {minutes:02d} minutes {secs:02d} seconds"


def build_completed_post(
    exercise: Exercise,
    sets: list[dict[str, Any]] | None = None,
    *,
    session_duration_s: int = 15,
    content: str = "",
    notes: str = "",
    public: bool = False,
    tags: list[str] | None = None,
    time_zone: str | None = None,
) -> dict[str, Any]:
    """Build the ``post.create`` body for one exercise.

    ``sets`` use the same shape as the routine tools: ``weight_kg`` and
    ``reps`` for a weighted exercise, ``duration_s`` for a no-data one. A
    no-data exercise with no sets gets the 15-minute marker set the user's
    manual entries use.
    """
    if sets is None:
        sets = [{"duration_s": 900}] if exercise.code == "ND" else None
    if not sets:
        raise ValueError("Pass at least one set for this exercise.")

    encoded: list[dict[str, Any]] = []
    for index, raw in enumerate(sets):
        set_type = str(raw.get("type") or "normal")
        if set_type not in SET_TYPES:
            raise ValueError(
                f'Unknown set type "{set_type}". Use one of: {", ".join(sorted(SET_TYPES))}.'
            )
        input_one, input_two = encode_set(exercise.code, raw)
        encoded.append(
            {
                "setIndex": index,
                "setType": set_type,
                "inputOne": input_one,
                "inputTwo": input_two,
            }
        )

    return {
        "content": content,
        "sessionDuration": human_duration(session_duration_s),
        "sessionNotes": notes,
        "public": bool(public),
        "tags": list(tags or []),
        "timeZone": time_zone or local_timezone_name(),
        "exerciseData": [
            {
                "exerciseIndex": 0,
                "exerciseName": exercise.name,
                "exerciseId": exercise.exercise_id,
                "exerciseTypes": exercise.code,
                "setsData": encoded,
            }
        ],
    }


def create_completed(api: LiftoffAPI, payload: dict[str, Any]) -> dict[str, Any]:
    """Create the post and return the post object, tolerating either response shape."""
    result = api.mutate(CREATE_POST, payload) or {}
    if isinstance(result, dict) and isinstance(result.get("post"), dict):
        return result["post"]
    return result


def find_completed(
    posts: list[dict[str, Any]], day: date, exercise: str
) -> dict[str, Any] | None:
    """The first completed workout on ``day`` that contains ``exercise``."""
    for post in posts:
        if post.get("type", "WORKOUT") != "WORKOUT":
            continue
        if workout_date(post) != day:
            continue
        if matches_exercise(post, exercise):
            return post
    return None


def now_day() -> date:
    return datetime.now().astimezone().date()
