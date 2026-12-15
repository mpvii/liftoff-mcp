"""Derived per-muscle training status: a recovery estimate, not Liftoff's own bodygraph.

Liftoff's API has no soreness/readiness query (the app's bodygraph is a
per-post PNG and no tRPC procedure we could find returns a muscle state). This
module estimates the same idea locally from your logged workouts: each exercise
maps to primary and secondary muscles via ``data/muscle_map.json``, primary sets
count 1.0 and secondary sets 0.5, and a simple recovery window per muscle gives
``recovering`` / ``ready`` / ``untrained``. It is a heuristic and should be
reported as derived, not as a number from Liftoff.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .units import code as normalise_code
from .workouts import local_zone, parse_started

_DATA_FILE = Path(__file__).with_name("data") / "muscle_map.json"

# Base recovery windows in hours, before the set-count adjustment.
LARGE_MUSCLES = {
    "Quadriceps",
    "Hamstrings",
    "Glutes",
    "Lats",
    "Upper Back",
    "Lower Back",
    "Traps",
}
SMALL_MUSCLES = {"Calves", "Forearms", "Abductors", "Adductors"}
LARGE_HOURS = 72
MEDIUM_HOURS = 48
SMALL_HOURS = 36
SETS_FREE = 4  # credited sets that fit inside the base window
HOURS_PER_EXTRA_SET = 6
MAX_EXTRA_HOURS = 24
UNTRAINED_DAYS = 30

# Exercises that are weighted or bodyweight strength work; ND/DD entries
# (mobility holds, golf, football, cardio machines) carry no muscle load here.
LOAD_TYPES = {"WR", "BR", "AB"}


def load_muscle_map() -> dict[str, dict[str, Any]]:
    """Bundled exercise_id -> {name, muscle, primary, secondary} mapping."""
    raw = json.loads(_DATA_FILE.read_text(encoding="utf-8"))
    return dict(raw.get("exercises") or {})


def user_exercise_map(api: Any) -> dict[str, dict[str, Any]]:
    """Custom exercises carry their own muscle lists on the user record."""
    try:
        exercises = api.query("fitnessService.fetchUserExercises")
    except Exception:  # noqa: BLE001 - a missing/unavailable read must not break the report
        return {}
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(exercises, list):
        return out
    for entry in exercises:
        if not isinstance(entry, dict):
            continue
        exercise_id = str(entry.get("id") or "")
        if not exercise_id:
            continue
        primary = [str(m).strip() for m in entry.get("primaryMuscles") or [] if str(m).strip()]
        secondary = [str(m).strip() for m in entry.get("secondaryMuscles") or [] if str(m).strip()]
        if not primary:
            continue
        out[exercise_id] = {
            "name": entry.get("name"),
            "muscle": entry.get("muscle"),
            "primary": primary,
            "secondary": secondary,
        }
    return out


def _base_recovery_hours(muscle: str) -> int:
    if muscle in LARGE_MUSCLES:
        return LARGE_HOURS
    if muscle in SMALL_MUSCLES:
        return SMALL_HOURS
    return MEDIUM_HOURS


def _recovery_hours(muscle: str, last_credit: float) -> int:
    extra = min(MAX_EXTRA_HOURS, HOURS_PER_EXTRA_SET * max(0.0, last_credit - SETS_FREE))
    return int(round(_base_recovery_hours(muscle) + extra))


def _session_credits(
    post: dict[str, Any], mapping: dict[str, dict[str, Any]], unmapped: dict[str, str]
) -> dict[str, float]:
    """Credited sets per muscle for one post: primary 1.0, secondary 0.5 per set."""
    credits: dict[str, float] = {}
    for item in post.get("exerciseData") or []:
        if normalise_code(item.get("exerciseTypes")) not in LOAD_TYPES:
            continue
        exercise_id = str(item.get("exerciseId") or "")
        entry = mapping.get(exercise_id)
        if not entry:
            if exercise_id:
                unmapped[exercise_id] = str(item.get("exerciseName") or exercise_id)
            continue
        sets = len(item.get("setsData") or [])
        if not sets:
            continue
        for muscle in entry.get("primary") or []:
            credits[muscle] = credits.get(muscle, 0.0) + sets
        for muscle in entry.get("secondary") or []:
            credits[muscle] = credits.get(muscle, 0.0) + 0.5 * sets
    return credits


def _latest_bodygraph_url(posts: list[dict[str, Any]]) -> str | None:
    for post in sorted(posts, key=lambda p: str(p.get("startedAt") or ""), reverse=True):
        for media in post.get("PostMedia") or []:
            if media.get("type") == "bodygraph" and media.get("uri"):
                return str(media.get("uri"))
    return None


def muscle_status_report(
    api: Any,
    days: int = 14,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Per-muscle recovery estimate from logged workouts (read-only)."""
    if days < 1:
        raise ValueError("days must be at least 1")
    now = now or datetime.now(local_zone())
    if now.tzinfo is None:
        now = now.replace(tzinfo=local_zone())

    mapping = load_muscle_map()
    mapping.update({k: v for k, v in user_exercise_map(api).items() if k not in mapping})
    unmapped: dict[str, str] = {}

    posts = [p for p in api.posts() if p.get("type", "WORKOUT") == "WORKOUT"]
    sessions: list[tuple[datetime, dict[str, float]]] = []
    for post in posts:
        credits = _session_credits(post, mapping, unmapped)
        if credits:
            started = parse_started(str(post.get("startedAt") or post.get("postedAt") or ""))
            sessions.append((started.astimezone(now.tzinfo), credits))
    sessions.sort(key=lambda pair: pair[0])

    window_start = now - timedelta(days=days)
    muscles_seen: set[str] = set()
    for _, credits in sessions:
        muscles_seen.update(credits)

    rows: list[dict[str, Any]] = []
    for muscle in sorted(muscles_seen):
        history = [(started, credits[muscle]) for started, credits in sessions if muscle in credits]
        if not history:
            continue
        last_started, last_credit = history[-1]
        hours_since = (now - last_started).total_seconds() / 3600.0
        recovery_hours = _recovery_hours(muscle, last_credit)
        sets_in_window = sum(credit for started, credit in history if started >= window_start)
        if hours_since < recovery_hours:
            status = "recovering"
        elif (now - last_started) > timedelta(days=UNTRAINED_DAYS):
            status = "untrained"
        else:
            status = "ready"
        ready_at = last_started + timedelta(hours=recovery_hours)
        rows.append(
            {
                "muscle": muscle,
                "status": status,
                "last_trained": last_started.date().isoformat(),
                "hours_since": round(hours_since, 1),
                "recovery_hours": recovery_hours,
                "ready_at": ready_at.isoformat(),
                "last_session_sets": round(last_credit, 1),
                "sets_in_window": round(sets_in_window, 1),
            }
        )

    rows.sort(key=lambda row: (row["hours_since"], row["muscle"]))
    latest_started = sessions[-1][0] if sessions else None

    return {
        "source": "derived",
        "note": (
            "Estimated locally from your logged workouts and a bundled exercise-to-muscle "
            "map. Liftoff's API exposes no soreness or readiness query, so this is NOT "
            "the app's own readout. Treat soreness as self-reported, not measured."
        ),
        "generated_at": now.isoformat(),
        "window_days": days,
        "recovery_rule": (
            f"base {LARGE_HOURS}h for legs/back, {MEDIUM_HOURS}h for chest/shoulders/arms/core, "
            f"{SMALL_HOURS}h for calves/forearms; +{HOURS_PER_EXTRA_SET}h per credited set above "
            f"{SETS_FREE} in the last session (max +{MAX_EXTRA_HOURS}h). Primary sets count 1.0, "
            "secondary sets 0.5."
        ),
        "recovering": [row for row in rows if row["status"] == "recovering"],
        "ready": [row for row in rows if row["status"] == "ready"],
        "untrained": [row for row in rows if row["status"] == "untrained"],
        "muscles": rows,
        "latest_workout": {
            "date": latest_started.date().isoformat() if latest_started else None,
            "bodygraph_url": _latest_bodygraph_url(posts),
        },
        "unmapped_exercises": dict(sorted(unmapped.items())),
    }
