"""The schedule and plan side of Liftoff.

Two related models live here:

- ``workoutSchedule.get`` returns concrete scheduled workouts (a routine on a
  date), which is what the weekly calendar shows. ``addWorkout``,
  ``moveWorkout`` and ``removeWorkout`` manage those.
- ``schedule.getSchedule`` returns the recurring weekly template: one entry per
  weekday with a type (``GENERATED_WORKOUT``, ``USER_PRESET`` or ``REST``) and,
  for a user preset, ``metadata.userPresetId``. ``editSchedule`` upserts it.

``startPlan``/``editPlan``/``deletePlan`` manage Liftoff's generated training
plan. They are exposed but not used by the default routine scheduling flow.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from .api import LiftoffAPI
from .units import encode_set

SCHEDULE_GET = "schedule.getSchedule"
SCHEDULE_EDIT = "schedule.editSchedule"
WORKOUT_SCHEDULE_GET = "workoutSchedule.get"
WORKOUT_SCHEDULE_ADD = "workoutSchedule.addWorkout"
WORKOUT_SCHEDULE_ADD_ONE_OFF = "workoutSchedule.addOneOff"
WORKOUT_SCHEDULE_MOVE = "workoutSchedule.moveWorkout"
WORKOUT_SCHEDULE_REMOVE = "workoutSchedule.removeWorkout"
WORKOUT_SCHEDULE_UPDATE = "workoutSchedule.updateWorkout"
PLAN_START = "workoutSchedule.startPlan"
PLAN_EDIT = "workoutSchedule.editPlan"
PLAN_DELETE = "workoutSchedule.deletePlan"

DAY_NAMES = [
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
]
DAY_TYPES = {"GENERATED_WORKOUT", "USER_PRESET", "REST"}
GOALS = {"BECOME_STRONGER", "BUILD_MUSCLE", "LOSE_WEIGHT", "GET_TONED"}
STYLES = {
    "BODYBUILDING",
    "POWERLIFTING",
    "CALISTHENICS",
    "CIRCUIT_TRAINING",
    "HIIT",
    "STRETCHING",
}
COMPLEXITY = {"ADVANCED", "INTERMEDIATE", "BEGINNER"}
LOCATIONS = {"LARGE_GYM", "SMALL_GYM", "GARAGE_GYM", "AT_HOME", "BODYWEIGHT"}
MUSCLES = {"CHEST", "ARMS", "CORE", "LEGS", "SHOULDERS", "BACK"}
WORKOUT_TYPES = {
    "RECOVERED_MUSCLES",
    "PUSH_PULL_LEGS",
    "UPPER_LOWER",
    "PULL",
    "PUSH",
    "LEGS",
    "CHEST",
    "BACK",
    "SHOULDERS",
    "ARMS",
    "ABS",
    "UPPER_BODY",
    "FULL_BODY",
    "CARDIO",
}


def check_date(value: str) -> str:
    """Validate the ``yyyy-MM-dd`` dates the schedule procedures require."""
    text = str(value).strip()
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"Expected a date as yyyy-MM-dd (got {value!r}).") from exc
    return text


def _normalise_workout(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "date": str(row.get("date", ""))[:10],
        "name": row.get("routineName") or row.get("workoutName") or row.get("type"),
        "type": row.get("type"),
        "routine_id": row.get("userPresetId"),
        "plan_id": row.get("planId"),
        "start_minutes": row.get("startMinutes"),
        "completed": bool(row.get("completedAt")),
        "skipped": bool(row.get("skippedAt")),
        "post_id": row.get("postId"),
    }


def list_scheduled(
    api: LiftoffAPI, from_date: str, to_date: str, unit: str = "kg"
) -> dict[str, Any]:
    """Concrete scheduled workouts between two dates, grouped by day."""
    start = check_date(from_date)
    end = check_date(to_date)
    if end < start:
        raise ValueError("`to_date` is before `from_date`.")
    if unit not in {"kg", "lbs"}:
        raise ValueError("unit must be 'kg' or 'lbs'.")

    rows = api.query(
        WORKOUT_SCHEDULE_GET, {"unit": unit, "from": start, "to": end}
    ) or []
    days: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        item = _normalise_workout(row)
        days.setdefault(item["date"], []).append(item)
    return {
        "from": start,
        "to": end,
        "count": len(rows),
        "days": [
            {"date": date, "workouts": days[date]} for date in sorted(days)
        ],
    }


def week_schedule(api: LiftoffAPI) -> dict[str, Any]:
    """The recurring weekly template, one row per weekday (latest wins)."""
    rows = api.query(SCHEDULE_GET) or []
    latest: dict[int, dict[str, Any]] = {}
    for row in rows:
        index = row.get("dayIndex")
        if isinstance(index, int) and 0 <= index <= 6:
            latest[index] = row

    days = []
    for index in range(7):
        row = latest.get(index, {})
        meta = row.get("metadata") or {}
        days.append(
            {
                "day_index": index,
                "day": DAY_NAMES[index],
                "type": row.get("dayType", "REST"),
                "routine_id": meta.get("userPresetId"),
                "reminder_offset_minutes": row.get("reminderOffsetMinutes"),
            }
        )
    return {"count": len(days), "days": days}


def _routine_entry(day: dict[str, Any]) -> dict[str, Any]:
    index = day.get("day_index")
    if not isinstance(index, int) or not 0 <= index <= 6:
        raise ValueError("Each day needs day_index 0-6 (0 = Sunday).")
    day_type = str(day.get("type", "REST")).upper()
    if day_type not in DAY_TYPES:
        allowed = ", ".join(sorted(DAY_TYPES))
        raise ValueError(f"day type must be one of {allowed} (got {day_type!r}).")

    entry: dict[str, Any] = {
        "dayIndex": index,
        "dayType": day_type,
        "reminderOffsetMinutes": int(day.get("reminder_offset_minutes", 540)),
    }
    if day_type == "USER_PRESET":
        routine = str(day.get("routine_id") or "").strip()
        if not routine:
            raise ValueError(f"{DAY_NAMES[index]} is a USER_PRESET but has no routine_id.")
        entry["metadata"] = {"userPresetId": routine}
    return entry


def build_week_payload(
    days: list[dict[str, Any]], time_zone: str = "Europe/London"
) -> dict[str, Any]:
    if not days:
        raise ValueError("Pass at least one day.")
    if not str(time_zone).strip():
        raise ValueError("time_zone is required (e.g. Europe/London).")
    return {
        "timeZone": str(time_zone).strip(),
        "scheduleData": [_routine_entry(day) for day in days],
    }


def edit_week(
    api: LiftoffAPI, days: list[dict[str, Any]], time_zone: str = "Europe/London"
) -> Any:
    return api.mutate(SCHEDULE_EDIT, build_week_payload(days, time_zone))


def add_workout(api: LiftoffAPI, preset_id: str, date: str) -> dict[str, Any]:
    payload = {"userPresetId": str(preset_id), "date": check_date(date)}
    return api.mutate(WORKOUT_SCHEDULE_ADD, payload) or {}


def build_one_off_payload(
    date: str,
    workout_name: str,
    exercises: list[dict[str, Any]],
    *,
    duration_minutes: int = 50,
    type_of_workout: str = "FULL_BODY",
    complexity: str = "INTERMEDIATE",
    tags: list[str] | None = None,
    equipment: list[str] | None = None,
) -> dict[str, Any]:
    """Build the ad-hoc workout object ``addOneOff`` expects.

    Each exercise is a tool-level entry with ``exercise_id``, ``name``, ``type``
    and ``sets`` (``weight_kg``/``reps``, or ``duration_s`` for mobility).  The
    sets are encoded to Liftoff's pounds-and-reps pair here.
    """
    day = check_date(date)
    name = str(workout_name).strip()
    if not name:
        raise ValueError("A one-off workout needs a name.")
    if not exercises:
        raise ValueError("A one-off workout needs at least one exercise.")

    kind = str(type_of_workout).upper()
    if kind not in WORKOUT_TYPES:
        raise ValueError(
            f"type_of_workout must be one of {', '.join(sorted(WORKOUT_TYPES))}."
        )
    level = str(complexity).upper()
    if level not in COMPLEXITY:
        raise ValueError(f"complexity must be one of {', '.join(sorted(COMPLEXITY))}.")
    minutes = int(duration_minutes)
    if minutes < 1:
        raise ValueError("duration_minutes must be at least 1.")

    built: list[dict[str, Any]] = []
    for item in exercises:
        code = str(item.get("type") or "WR")
        exercise_id = str(item.get("exercise_id") or "").strip()
        exercise_name = str(item.get("name") or "").strip()
        if not exercise_id or not exercise_name:
            raise ValueError("Each exercise needs an id and a name.")
        raw_sets = item.get("sets") or []
        if not raw_sets:
            raise ValueError(f'"{exercise_name}" has no sets.')

        sets = []
        for set_index, raw in enumerate(raw_sets):
            if not isinstance(raw, dict):
                raise ValueError("Each set must be an object, e.g. {weight_kg: 80, reps: 8}")
            if code in {"BR", "WR"} and not any(
                key in raw for key in ("weight_kg", "weight_lb", "input_one", "input_two")
            ):
                raw = {**raw, "weight_kg": 0}
            try:
                input_one, input_two = encode_set(code, raw)
            except ValueError as exc:
                raise ValueError(f'"{exercise_name}" set {set_index + 1}: {exc}') from None
            sets.append(
                {
                    "inputOne": input_one,
                    "inputTwo": input_two,
                    "setType": str(raw.get("type") or "normal").lower(),
                }
            )
        built.append(
            {
                "exerciseId": exercise_id,
                "exerciseName": exercise_name,
                "exerciseTypes": code,
                "sets": sets,
            }
        )

    workout = {
        "titleTags": [str(tag) for tag in tags or []],
        "exercises": built,
        "equipment": [str(item) for item in equipment or []],
        "complexity": level,
        "duration": minutes,
        "typeOfWorkout": kind,
        "generatedAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    return {"date": day, "workout": workout, "workoutName": name}


def add_one_off(api: LiftoffAPI, payload: dict[str, Any]) -> dict[str, Any]:
    return (
        api.mutate(
            WORKOUT_SCHEDULE_ADD_ONE_OFF,
            payload,
            meta_values={"workout.generatedAt": ["Date"]},
        )
        or {}
    )


def move_workout(api: LiftoffAPI, scheduled_workout_id: str, date: str) -> Any:
    payload = {
        "scheduledWorkoutId": str(scheduled_workout_id),
        "date": check_date(date),
    }
    return api.mutate(WORKOUT_SCHEDULE_MOVE, payload)


def remove_workout(api: LiftoffAPI, scheduled_workout_id: str) -> Any:
    return api.mutate(
        WORKOUT_SCHEDULE_REMOVE, {"scheduledWorkoutId": str(scheduled_workout_id)}
    )


def build_update_payload(
    scheduled_workout_id: str,
    *,
    removed: list[dict[str, Any]] | None = None,
    swapped: list[dict[str, Any]] | None = None,
    edits: list[dict[str, Any]] | None = None,
    added: list[dict[str, Any]] | None = None,
    unit: str = "kg",
) -> dict[str, Any]:
    if unit not in {"kg", "lbs"}:
        raise ValueError("unit must be 'kg' or 'lbs'.")
    return {
        "scheduledWorkoutId": str(scheduled_workout_id),
        "unit": unit,
        "removed": removed or [],
        "swapped": swapped or [],
        "edits": edits or [],
        "added": added or [],
    }


def update_workout(api: LiftoffAPI, payload: dict[str, Any]) -> Any:
    return api.mutate(WORKOUT_SCHEDULE_UPDATE, payload)


def build_plan_payload(
    *,
    goal: str,
    styles: list[str],
    available_days: list[int],
    workouts_per_week: int,
    focus_muscles: list[str],
    equipment: list[str],
    workout_duration_minutes: int,
    complexity: str = "INTERMEDIATE",
    location: str = "LARGE_GYM",
    unit: str = "kg",
    load_inventory: dict[str, Any] | None = None,
) -> dict[str, Any]:
    goal = str(goal).upper()
    if goal not in GOALS:
        raise ValueError(f"goal must be one of {', '.join(sorted(GOALS))}.")
    chosen = [str(s).upper() for s in styles]
    bad = [s for s in chosen if s not in STYLES]
    if not chosen or bad:
        raise ValueError(
            f"styles must be a non-empty subset of {', '.join(sorted(STYLES))}."
        )
    days = [int(d) for d in available_days]
    if not days or any(d < 0 or d > 6 for d in days):
        raise ValueError("available_days must be day indexes 0-6 (0 = Sunday).")
    count = int(workouts_per_week)
    if not 1 <= count <= 7:
        raise ValueError("workouts_per_week must be between 1 and 7.")
    muscles = [str(m).upper() for m in focus_muscles]
    bad = [m for m in muscles if m not in MUSCLES]
    if bad:
        raise ValueError(
            f"focus_muscles must be a subset of {', '.join(sorted(MUSCLES))}."
        )
    complexity = str(complexity).upper()
    if complexity not in COMPLEXITY:
        raise ValueError(
            f"complexity must be one of {', '.join(sorted(COMPLEXITY))}."
        )
    location = str(location).upper()
    if location not in LOCATIONS:
        raise ValueError(f"location must be one of {', '.join(sorted(LOCATIONS))}.")
    if unit not in {"kg", "lbs"}:
        raise ValueError("unit must be 'kg' or 'lbs'.")
    seconds = int(workout_duration_minutes) * 60
    if seconds < 600:
        raise ValueError("workout_duration_minutes must be at least 10.")

    return {
        "goal": goal,
        "chosenStyles": chosen,
        "availableDays": days,
        "workoutsPerWeek": count,
        "focusMuscles": muscles,
        "equipment": [str(e) for e in equipment],
        "loadInventory": load_inventory or {"version": 1},
        "workoutDuration": seconds,
        "complexity": complexity,
        "location": location,
        "unit": unit,
        # The current API only accepts null here; the split is inferred by the
        # generator from the styles and available days.
        "workoutSplit": None,
    }


def start_plan(api: LiftoffAPI, payload: dict[str, Any]) -> Any:
    return api.mutate(PLAN_START, payload)


def edit_plan(
    api: LiftoffAPI, plan_id: str, changes: dict[str, Any], unit: str = "kg"
) -> Any:
    if unit not in {"kg", "lbs"}:
        raise ValueError("unit must be 'kg' or 'lbs'.")
    return api.mutate(
        PLAN_EDIT,
        {"planId": str(plan_id), "changes": changes, "unit": unit},
    )


def delete_plan(api: LiftoffAPI, plan_id: str) -> Any:
    return api.mutate(PLAN_DELETE, {"planId": str(plan_id)})
