"""Read-side views over workouts and bodyweight, in kilograms."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from .units import DecodedSet, kg, lb_to_kg, normalize_name
from .units import code as normalise_code

_RELATIVE = re.compile(r"^(\d+)([dwmy])$")


def local_zone() -> timezone:
    return datetime.now().astimezone().tzinfo or UTC


def parse_started(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        parsed = datetime.now(UTC)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def workout_date(post: dict[str, Any]) -> date:
    return parse_started(str(post.get("startedAt") or post.get("postedAt") or "")).astimezone(
        local_zone()
    ).date()


def parse_window(value: str | date | None, *, end: bool = False) -> date | None:
    """today | yesterday | YYYY-MM-DD | Nd/Nw/Nm/Ny, as in liftoff-export."""
    if value is None or value == "":
        return None
    today = datetime.now(local_zone()).date()
    text = str(value).strip().lower()
    if text == "today":
        return today
    if text == "yesterday":
        return today - timedelta(days=1)
    if match := _RELATIVE.match(text):
        count, unit = int(match.group(1)), match.group(2)
        days = {"d": 1, "w": 7, "m": 30, "y": 365}[unit] * count
        return today - timedelta(days=days)
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f'Bad date "{value}". Use today, yesterday, YYYY-MM-DD, or 30d/4w/6m/1y.'
        ) from exc


def in_window(post: dict[str, Any], since: str | None, until: str | None) -> bool:
    day = workout_date(post)
    start = parse_window(since)
    end = parse_window(until)
    if start and day < start:
        return False
    if end and day > end:
        return False
    return True


def bodygraph_url(post: dict[str, Any]) -> str | None:
    """The Liftoff-rendered bodygraph image attached to a post, if any."""
    for media in post.get("PostMedia") or []:
        if media.get("type") == "bodygraph" and media.get("uri"):
            return str(media.get("uri"))
    return None


def summarise_workout(post: dict[str, Any], include_sets: bool = True) -> dict[str, Any]:
    exercises = []
    total_sets = 0
    volume = 0.0
    for item in post.get("exerciseData") or []:
        exercise_code = normalise_code(item.get("exerciseTypes"))
        sets = []
        for raw in item.get("setsData") or []:
            decoded = DecodedSet(
                set_type=str(raw.get("setType") or "normal"),
                input_one=float(raw.get("inputOne") or 0),
                input_two=float(raw.get("inputTwo") or 0),
            ).as_dict(exercise_code)
            sets.append(decoded)
            if exercise_code in {"WR", "AB", "BR"}:
                one = float(raw.get("inputOne") or 0)
                volume += lb_to_kg(one) * float(raw.get("inputTwo") or 0)
        total_sets += len(sets)
        entry: dict[str, Any] = {
            "name": item.get("exerciseName"),
            "exercise_id": item.get("exerciseId"),
            "type": exercise_code,
            "set_count": len(sets),
        }
        if include_sets:
            entry["sets"] = sets
        exercises.append(entry)

    bodyweight = post.get("bodyweight")
    return {
        "id": post.get("id"),
        "date": workout_date(post).isoformat(),
        "started_at": post.get("startedAt"),
        "title": post.get("title") or None,
        "duration": post.get("sessionDuration") or None,
        "bodyweight_kg": kg(lb_to_kg(float(bodyweight))) if bodyweight not in (None, "") else None,
        "exercise_count": len(exercises),
        "set_count": total_sets,
        "volume_kg": kg(volume),
        "bodygraph_url": bodygraph_url(post),
        "exercises": exercises,
    }


def matches_exercise(post: dict[str, Any], needle: str) -> bool:
    wanted = normalize_name(needle)
    if not wanted:
        return True
    words = wanted.split()
    for item in post.get("exerciseData") or []:
        hay = normalize_name(str(item.get("exerciseName") or ""))
        hay_words = hay.split()
        if all(any(word.startswith(part) for word in hay_words) for part in words):
            return True
    return False


def list_workouts(
    api,
    since: str | None = None,
    until: str | None = None,
    exercise: str | None = None,
    limit: int = 20,
    include_sets: bool = True,
) -> dict[str, Any]:
    posts = [p for p in api.posts() if p.get("type", "WORKOUT") == "WORKOUT"]
    posts = [p for p in posts if in_window(p, since, until)]
    if exercise:
        posts = [p for p in posts if matches_exercise(p, exercise)]
    posts.sort(key=lambda p: str(p.get("startedAt") or ""), reverse=True)
    window = posts[: max(1, limit)]
    return {
        "count": len(posts),
        "returned": len(window),
        "since": since,
        "until": until,
        "workouts": [summarise_workout(p, include_sets=include_sets) for p in window],
    }


def list_bodyweights(
    api, since: str | None = None, until: str | None = None
) -> dict[str, Any]:
    rows = []
    for post in api.posts():
        raw = post.get("bodyweight")
        if raw in (None, ""):
            continue
        if not in_window(post, since, until):
            continue
        rows.append(
            {
                "date": workout_date(post).isoformat(),
                "weight_kg": kg(lb_to_kg(float(raw))),
                "weight_lb": kg(float(raw)),
            }
        )
    rows.sort(key=lambda row: row["date"])
    return {"count": len(rows), "bodyweights": rows}
