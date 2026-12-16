"""The MCP surface for Liftoff.

Run over stdio with ``liftoff-mcp`` (how OpenCode launches it) or over HTTP with
``liftoff-mcp --transport streamable-http --port 8766``.

Writes are gated: create/update/delete return a preview unless the caller passes
``confirm=true``. Every weight crossing this boundary is kilograms; Liftoff's
pounds appear only as ``weight_lb`` for reference.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Any

from mcp.server import MCPServer

from .api import AuthError, LiftoffAPI
from .catalog import Catalog
from .completed import build_completed_post, create_completed
from .exercises import build_exercise
from .nutrition import (
    FOOD_LOGS_BY_DATE,
    FOODS,
    MACRO_GOALS,
    build_custom_food,
    build_food_log,
    build_goal_payload,
    build_manual_log,
    build_update_custom_food,
    create_custom_food,
    day_query,
    delete_log,
    describe_log,
    find_food,
    goals_from_api,
    log_food,
    normalise_meal,
    remove_food,
    resolve_date,
    resolve_time_zone,
    set_goals,
    summarise_day,
    summarise_entry,
    summarise_food,
    update_custom_food,
)
from .nutrition import (
    catalogue as food_catalogue,
)
from .recovery import muscle_status_report
from .routines import (
    create_routine,
    delete_routine,
    find_preset,
    summarise_preset,
    total_volume_kg,
    update_routine,
)
from .schedule import (
    add_one_off,
    add_workout,
    build_one_off_payload,
    build_plan_payload,
    build_update_payload,
    build_week_payload,
    check_date,
    delete_plan,
    edit_plan,
    edit_week,
    list_scheduled,
    move_workout,
    remove_workout,
    start_plan,
    update_workout,
    week_schedule,
)
from .workouts import list_bodyweights, list_workouts

INSTRUCTIONS = """\
This server reads and writes your Liftoff (gymbros.com) training data.

Rules that matter:
- Weights are KILOGRAMS at this boundary (matching the gym repo). Liftoff itself
  stores pounds; the tool converts both ways. `weight_lb` is included only for
  reference. Never report a pound value as kilograms.
- Writes are dry-run by default. `routine_create`, `routine_update`,
  `routine_delete`, `exercise_create` and `exercise_delete` return exactly what
  would change and write nothing unless you pass `confirm=true`. Preview first,
  then confirm.
- Read the routine before replacing it: `routine_update` is a full replacement
  (Liftoff's editPreset has no partial mode), so fetch it with `routine_show`,
  edit the list, and pass the whole thing back.
- Exercise names resolve against what you have actually logged plus your saved
  routines, so "bench" finds "Incline Dumbbell Bench Press". A movement you have
  never logged is not in the catalogue — add it with `exercise_create` first.
  If a name is ambiguous the tool says so and lists the candidates; do not guess.
- Liftoff assigns its own ids on create; the returned routine is authoritative.
- The schedule is two things: `schedule_week` (the recurring weekday template)
  and `schedule_get` (concrete workouts on dates). Use `schedule_add_workout`
  to put a saved routine on a date; `schedule_set_week` to set the template.
  Both are dry-run unless `confirm=true`.
- Nutrition is a diary plus a macro goal. `nutrition_day` reviews today (or a
  date), `nutrition_foods` finds saved foods, and `nutrition_log_food` writes
  one entry. Catalogue macros are per 100 g; the tool scales them to the serving
  you ask for. `nutrition_log_food`, `nutrition_delete_log`,
  `nutrition_create_food` and `nutrition_set_goals` are dry-run unless
  `confirm=true`.
- `workout_log` writes a completed workout at the current time, dry-run unless
  `confirm=true`. It cannot backdate. The Stack speed-session marker is normally
  written by `liftoff-sync-stack`, which only syncs a session from today.

Typical flow for "make me a push routine with bench 3x8 at 80kg and dips 3x10":
1. `exercises_search` if a name is uncertain.
2. `routine_create` without confirm -> inspect the preview.
3. `routine_create` with confirm=true -> written to Liftoff.

Typical flow for "log 150g of salmon for dinner":
1. `nutrition_foods` with "salmon" -> the saved food and its per-100g macros.
2. `nutrition_log_food` with food and grams, no confirm -> inspect the preview.
3. Repeat with confirm=true -> written to today's diary.
"""

mcp = MCPServer("liftoff", instructions=INSTRUCTIONS)


def _api() -> LiftoffAPI:
    return LiftoffAPI()


def _catalog(api: LiftoffAPI) -> Catalog:
    return Catalog.from_api(api)


@mcp.tool()
def status() -> dict[str, Any]:
    """Check auth and show a one-line summary of your Liftoff data.

    Read-only. Confirms the CLI login is still valid and reports the API host,
    routine count, workout count and latest workout date.
    """
    api = _api()
    try:
        tokens = api.tokens()
        presets = api.presets()
        posts = [p for p in api.posts() if p.get("type", "WORKOUT") == "WORKOUT"]
        latest = max((str(p.get("startedAt") or "") for p in posts), default="") or None
        return {
            "signed_in": True,
            "token_expires_at": tokens.expires_at.isoformat(),
            "api_base": api.base_url,
            "routines": len(presets),
            "workouts": len(posts),
            "latest_workout": latest,
        }
    except AuthError as exc:
        return {"signed_in": False, "error": str(exc)}


@mcp.tool()
def routines_list() -> dict[str, Any]:
    """List your saved routines (names, ids, exercise and set counts, volume).

    Read-only. Volume is the sum of weight x reps for weighted exercises, in kg.
    """
    api = _api()
    presets = api.presets()
    out = []
    for preset in presets:
        summary = summarise_preset(preset, include_sets=False)
        summary["volume_kg"] = total_volume_kg(preset)
        summary["folder_id"] = preset.get("folderId")
        out.append(summary)
    out.sort(key=lambda item: str(item["name"]).lower())
    return {"count": len(out), "routines": out}


@mcp.tool()
def routine_show(name_or_id: str, include_sets: bool = True) -> dict[str, Any]:
    """Show one routine by name (case-insensitive) or id, with every set in kg.

    Read-only. Use this before `routine_update`, which replaces the whole
    routine and therefore needs the complete exercise list back. Each exercise
    includes its nullable `superset` field.
    """
    api = _api()
    preset = find_preset(api.presets(), name_or_id)
    result = summarise_preset(preset, include_sets=include_sets)
    result["volume_kg"] = total_volume_kg(preset)
    result["folder_id"] = preset.get("folderId")
    return result


@mcp.tool()
def exercises_search(query: str, limit: int = 10) -> dict[str, Any]:
    """Find exercises you have logged or saved, returning their Liftoff ids.

    Read-only. Matching is loose: "bench" finds "Incline Dumbbell Bench Press".
    Use `exercise_id` in routine tools when a name is ambiguous.
    """
    api = _api()
    matches = _catalog(api).search(query, limit=limit)
    return {
        "query": query,
        "count": len(matches),
        "exercises": [entry.as_dict() for entry in matches],
    }


@mcp.tool()
def exercise_create(
    name: str,
    exercise_type: str,
    muscle: str,
    primary_muscles: list[str],
    secondary_muscles: list[str] | None = None,
    equipment: list[str] | None = None,
    difficulty: str = "BEGINNER",
    instructions: str = "",
    confirm: bool = False,
) -> dict[str, Any]:
    """Create a custom exercise in Liftoff (dry-run unless confirm=true).

    Use this for movements that are not in your history yet — mobility drills,
    med-ball throws, speed-stick swings. `exercise_type` is one of:
    WR (weight & reps), BR (bodyweight & reps), DD (distance & duration),
    WD (weight & distance), ND (no data — duration only; use `duration_s` when
    adding it to a routine).

    `muscle` is the broad group (Core, Hips, Shoulders, Full Body, ...);
    `primary_muscles` is a non-empty list. The mutation returns the new
    exercise with the id the routine tools need. Nothing is written until the
    call is repeated with confirm=true.
    """
    payload = build_exercise(
        name,
        exercise_type,
        muscle,
        primary_muscles,
        secondary_muscles=secondary_muscles,
        equipment=equipment,
        difficulty=difficulty,
        instructions=instructions,
    )
    if not confirm:
        return {
            "dry_run": True,
            "would_create": payload,
            "note": "Nothing was written. Call again with confirm=true to create it.",
        }
    created = _api().create_exercise(payload)
    return {"dry_run": False, "created": created}


@mcp.tool()
def exercise_delete(exercise_id: str, confirm: bool = False) -> dict[str, Any]:
    """Delete a custom exercise by id (dry-run unless confirm=true).

    Only custom exercises can be deleted; built-in catalogue entries are not
    yours to remove. Deleting one that is still used by a routine may leave
    that routine pointing at a missing id, so check first.
    """
    if not confirm:
        return {
            "dry_run": True,
            "would_delete": {"exercise_id": exercise_id},
            "note": "Nothing was deleted. Call again with confirm=true to delete it.",
        }
    deleted = _api().delete_exercise(str(exercise_id))
    return {"dry_run": False, "deleted": deleted}


@mcp.tool()
def workouts_list(
    since: str | None = None,
    until: str | None = None,
    exercise: str | None = None,
    limit: int = 20,
    include_sets: bool = True,
) -> dict[str, Any]:
    """List workouts, newest first, with sets in kg.

    Read-only. Dates: today | yesterday | YYYY-MM-DD | 30d | 4w | 6m | 1y.
    Workout dates are local. `exercise` filters with word-prefix matching
    ("bench" matches "Bench Press"). `volume_kg` sums weight x reps.
    """
    return list_workouts(
        _api(),
        since=since,
        until=until,
        exercise=exercise,
        limit=limit,
        include_sets=include_sets,
    )


@mcp.tool()
def bodyweights_list(since: str | None = None, until: str | None = None) -> dict[str, Any]:
    """List recorded bodyweights in kg, oldest first.

    Read-only. Liftoff only records a bodyweight on days you logged a workout,
    so gaps are rest days, not missing data.
    """
    return list_bodyweights(_api(), since=since, until=until)


@mcp.tool()
def muscle_status(days: int = 14) -> dict[str, Any]:
    """Derived per-muscle recovery estimate: recovering, ready, or untrained.

    Read-only. Liftoff's API exposes no soreness/readiness query, so this is
    computed from your logged workouts plus a bundled exercise -> muscle map
    (the app's own bodygraph is a per-workout image, not a query). Primary
    muscles take full set credit and secondary muscles half; `recovery_hours`
    is 72 h for legs/back, 48 h for chest/shoulders/arms/core and 36 h for
    calves/forearms, plus 6 h per credited set above 4 in the last session
    (max +24 h). It is an estimate, not the app's own readout — check how you
    actually feel before changing a session. `days` sets the window for
    `sets_in_window`; `latest_workout.bodygraph_url` links Liftoff's rendered
    bodygraph image for the most recent session.
    """
    return muscle_status_report(_api(), days=days)


@mcp.tool()
def workout_log(
    exercise: str,
    sets: list[dict[str, Any]] | None = None,
    session_duration_s: int = 15,
    notes: str = "",
    content: str = "",
    public: bool = False,
    tags: list[str] | None = None,
    time_zone: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Log a completed workout at the current time (dry-run unless confirm=true).

    `exercise` is a name or an id from `exercises_search`. A no-data exercise
    such as the "Speed Training" marker defaults to one 900 s set; a weighted
    exercise needs sets like `{"weight_kg": 80, "reps": 8}`.

    Liftoff timestamps the post itself, so this cannot backdate a workout. The
    preview is the exact body; nothing is written until `confirm=true`.
    """
    api = _api()
    catalog = Catalog.from_api(api)
    found = catalog.by_id(exercise) or catalog.resolve(exercise)
    payload = build_completed_post(
        found,
        sets,
        session_duration_s=session_duration_s,
        content=content,
        notes=notes,
        public=public,
        tags=tags,
        time_zone=time_zone,
    )
    if not confirm:
        return {
            "dry_run": True,
            "would_log": payload,
            "note": "Nothing was written. Call again with confirm=true to log it.",
        }
    return {"dry_run": False, "logged": create_completed(api, payload)}


@mcp.tool()
def nutrition_foods(query: str | None = None, limit: int = 50) -> dict[str, Any]:
    """Search the foods you have saved or used in Liftoff (macros per 100 g).

    Read-only. `query` matches the name or brand; omit it for the whole
    catalogue. The macros are per 100 g/ml, so use `grams` or `servings` with
    `nutrition_log_food` rather than copying them as a serving.
    """
    return food_catalogue(_api(), query=query, limit=limit)


@mcp.tool()
def nutrition_day(date: str | None = None, time_zone: str | None = None) -> dict[str, Any]:
    """Review one day's food diary: meals, totals and the remainder of the goals.

    Read-only. `date` is today (default), yesterday or yyyy-MM-dd. `time_zone`
    is an IANA name such as Europe/London; it defaults to LIFTOFF_TIME_ZONE or
    Europe/London. Each entry carries the id used by `nutrition_delete_log`.
    """
    api = _api()
    zone = resolve_time_zone(time_zone)
    day = resolve_date(date, zone)
    entries = list(api.query(FOOD_LOGS_BY_DATE, day_query(day, zone)) or [])
    goals = api.query(MACRO_GOALS) or {}
    return summarise_day(day, zone, entries, goals)


@mcp.tool()
def nutrition_goals() -> dict[str, Any]:
    """Read the four daily goals: calories, protein, carbs and fat.

    Read-only. `nutrition_set_goals` changes them.
    """
    return {"goals": goals_from_api(_api().query(MACRO_GOALS) or {})}


@mcp.tool()
def nutrition_log_food(
    food: str | None = None,
    name: str | None = None,
    meal: str | None = None,
    grams: float | None = None,
    servings: float | None = None,
    calories: float | None = None,
    protein_g: float | None = None,
    carbs_g: float | None = None,
    fat_g: float | None = None,
    fiber_g: float = 0,
    saturated_fat_g: float = 0,
    trans_fat_g: float = 0,
    brand: str = "",
    serving_size: float = 1,
    serving_unit: str = "serving",
    confirm: bool = False,
) -> dict[str, Any]:
    """Log one food to today's diary (dry-run unless confirm=true).

    Either pass `food` (a saved food name or id from `nutrition_foods`), or pass
    a `name` plus `calories`, `protein_g`, `carbs_g` and `fat_g`.

    With `food`, the catalogue's per-100 g macros are scaled to `grams` (e.g.
    150 g) or to `servings` portions; passing neither logs one portion. With a
    manual food, `serving_size`/`serving_unit` describe the serving those macros
    are for (default 1 serving).

    `meal` is breakfast, lunch, dinner, snack or uncategorized; omit it to infer
    from the time of day. Nothing is written until `confirm=true`.
    """
    api = _api()
    meal_type = normalise_meal(meal)
    if food:
        matched = find_food(list(api.query(FOODS) or []), food)
        payload = build_food_log(matched, meal=meal_type, grams=grams, servings=servings)
    else:
        if not name:
            raise ValueError("Pass `food` (a saved food) or a `name` with explicit macros.")
        missing = [
            label
            for label, value in (
                ("calories", calories),
                ("protein_g", protein_g),
                ("carbs_g", carbs_g),
                ("fat_g", fat_g),
            )
            if value is None
        ]
        if missing:
            raise ValueError("A manual food needs " + ", ".join(missing) + " (or pass `food`).")
        payload = build_manual_log(
            name=name,
            meal=meal_type,
            calories=calories,
            protein_g=protein_g,
            carbs_g=carbs_g,
            fat_g=fat_g,
            fiber_g=fiber_g,
            saturated_fat_g=saturated_fat_g,
            trans_fat_g=trans_fat_g,
            brand=brand,
            serving_size=serving_size,
            serving_unit=serving_unit,
        )
    summary = describe_log(payload)
    if not confirm:
        return {
            "dry_run": True,
            "would_log": payload,
            "summary": summary,
            "note": "Nothing was written. Call again with confirm=true to log it.",
        }
    created = log_food(api, payload)
    return {"dry_run": False, "summary": summary, "logged": created}


@mcp.tool()
def nutrition_delete_log(
    entry_id: str,
    date: str | None = None,
    time_zone: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Delete one food-log entry by id (dry-run unless confirm=true).

    Read `nutrition_day` first to get the id. Pass `date`/`time_zone` to make
    the preview show the entry that would go; either way the API returns the
    deleted entry when you confirm. Deletion cannot be undone.
    """
    api = _api()
    preview: dict[str, Any] = {"entry_id": entry_id}
    if date:
        zone = resolve_time_zone(time_zone)
        day = resolve_date(date, zone)
        entries = list(api.query(FOOD_LOGS_BY_DATE, day_query(day, zone)) or [])
        found = next((entry for entry in entries if str(entry.get("id")) == str(entry_id)), None)
        if found:
            preview["entry"] = summarise_entry(found)
        else:
            preview["note"] = "No entry with that id on that date."
    if not confirm:
        return {
            "dry_run": True,
            "would_delete": preview,
            "note": "Nothing was deleted. Call again with confirm=true to delete it.",
        }
    deleted = delete_log(api, entry_id)
    return {"dry_run": False, "deleted": deleted}


@mcp.tool()
def nutrition_create_food(
    name: str,
    calories: float,
    protein_g: float,
    carbs_g: float,
    fat_g: float,
    fiber_g: float = 0,
    saturated_fat_g: float = 0,
    trans_fat_g: float = 0,
    brand: str = "",
    serving_grams: float = 100,
    meal: str = "UNCATEGORIZED",
    confirm: bool = False,
) -> dict[str, Any]:
    """Create a custom food in your Liftoff catalogue (dry-run unless confirmed).

    Use this when a food is not in `nutrition_foods` and you will log it more
    than once. Macros are per 100 g/ml, matching Liftoff's catalogue.
    `serving_grams` is the portion Liftoff shows (default 100 g); the macros
    are rescaled to that serving when sent, because Liftoff normalises them
    back to per 100 g. Nothing is written until `confirm=true`.
    """
    payload = build_custom_food(
        name=name,
        meal=normalise_meal(meal),
        calories=calories,
        protein_g=protein_g,
        carbs_g=carbs_g,
        fat_g=fat_g,
        fiber_g=fiber_g,
        saturated_fat_g=saturated_fat_g,
        trans_fat_g=trans_fat_g,
        brand=brand,
        serving_grams=serving_grams,
    )
    if not confirm:
        return {
            "dry_run": True,
            "would_create": payload,
            "note": "Nothing was written. Call again with confirm=true to create it.",
        }
    created = create_custom_food(_api(), payload)
    return {"dry_run": False, "created": created}


@mcp.tool()
def nutrition_update_food(
    food_id: str,
    name: str | None = None,
    brand: str | None = None,
    calories: float | None = None,
    protein_g: float | None = None,
    carbs_g: float | None = None,
    fat_g: float | None = None,
    fiber_g: float | None = None,
    saturated_fat_g: float | None = None,
    trans_fat_g: float | None = None,
    serving_grams: float | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Edit a custom food in your Liftoff catalogue (dry-run unless confirm=true).

    Pass the food id from `nutrition_foods` and only the fields to change; the
    rest are kept from the current record (Liftoff replaces the whole food).
    Macros are per 100 g/ml, matching the catalogue. Only a custom food can be
    edited — a saved catalogue food has to be unsaved and saved again instead.
    Nothing is written until `confirm=true`.
    """
    api = _api()
    foods = list(api.query(FOODS) or [])
    food = next((item for item in foods if str(item.get("id")) == str(food_id)), None)
    if food is None:
        raise ValueError(f"No saved food with id {food_id!r}; check `nutrition_foods`.")
    payload = build_update_custom_food(
        food,
        name=name,
        brand=brand,
        calories=calories,
        protein_g=protein_g,
        carbs_g=carbs_g,
        fat_g=fat_g,
        fiber_g=fiber_g,
        saturated_fat_g=saturated_fat_g,
        trans_fat_g=trans_fat_g,
        serving_grams=serving_grams,
    )
    if not confirm:
        return {
            "dry_run": True,
            "current": summarise_food(food),
            "would_update": payload,
            "note": "Nothing was written. Call again with confirm=true to update it.",
        }
    updated = update_custom_food(api, payload)
    return {"dry_run": False, "updated": updated}


@mcp.tool()
def nutrition_delete_food(food_id: str, confirm: bool = False) -> dict[str, Any]:
    """Remove a food from your saved catalogue (dry-run unless confirm=true).

    Pass the id from `nutrition_foods`. A custom food is deleted; a food that was
    only saved/bookmarked is unsaved from your list. The diary entries already
    logged from it are not touched.
    """
    api = _api()
    foods = list(api.query(FOODS) or [])
    food = next((item for item in foods if str(item.get("id")) == str(food_id)), None)
    if food is None:
        raise ValueError(f"No saved food with id {food_id!r}; check `nutrition_foods`.")
    action = "delete_custom_food" if food.get("isCustom") else "unsave_food"
    if not confirm:
        return {
            "dry_run": True,
            "would_remove": summarise_food(food),
            "action": action,
            "note": "Nothing was changed. Call again with confirm=true to remove it.",
        }
    result = remove_food(api, food)
    return {"dry_run": False, "action": action, "removed": summarise_food(food), "result": result}


@mcp.tool()
def nutrition_set_goals(
    calories: float,
    protein_g: float,
    carbs_g: float,
    fat_g: float,
    confirm: bool = False,
) -> dict[str, Any]:
    """Set the four daily macro goals (dry-run unless confirm=true).

    All four are required because the app stores them together. The preview
    shows the current goals beside the new ones; nothing changes until you call
    again with `confirm=true`.
    """
    api = _api()
    current = goals_from_api(api.query(MACRO_GOALS) or {})
    payload = build_goal_payload(
        calories=calories, protein_g=protein_g, carbs_g=carbs_g, fat_g=fat_g
    )
    preview = {
        "current": current,
        "new": {
            "calories": calories,
            "protein_g": protein_g,
            "carbs_g": carbs_g,
            "fat_g": fat_g,
        },
    }
    if not confirm:
        return {
            "dry_run": True,
            "would_set": preview,
            "note": "Nothing was written. Call again with confirm=true to set them.",
        }
    updated = set_goals(api, payload)
    return {"dry_run": False, "goals": updated}


@mcp.tool()
def routine_create(
    name: str,
    exercises: list[dict[str, Any]],
    is_public: bool = False,
    confirm: bool = False,
) -> dict[str, Any]:
    """Create a routine in Liftoff (dry-run unless confirm=true).

    `exercises` is a list like:
      [{"exercise": "Bench Press",
        "sets": [{"weight_kg": 80, "reps": 8}, {"weight_kg": 80, "reps": 8}]},
       {"exercise": "Dips", "sets": [{"weight_kg": 0, "reps": 10}]}]

    Each exercise needs `exercise` (a name) or `exercise_id` (from
    exercises_search). Each set takes `weight_kg` and `reps` (or `duration_s`,
    `distance_km` for cardio), an optional `type` (normal/warmup/dropset), and an
    optional exercise-level `notes`. Weights are kilograms. An optional
    exercise-level `superset` is a non-empty string (Liftoff's nullable superset
    field, passed through as-is); omit it or pass null for a straight set.

    Nothing is written until you call this again with confirm=true; the first
    call returns the exact preview, including any duplicate routine names.
    """
    api = _api()
    return create_routine(
        api, _catalog(api), name, exercises, is_public=is_public, confirm=confirm
    )


@mcp.tool()
def routine_update(
    name_or_id: str,
    exercises: list[dict[str, Any]],
    name: str | None = None,
    is_public: bool | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Replace a routine's contents (dry-run unless confirm=true).

    Liftoff's edit has no partial mode: this replaces the WHOLE exercise list.
    Call `routine_show` first, modify that list, and pass all of it back.
    Set inputs and optional exercise-level `notes`/`superset` are the same shape
    as `routine_create` (kilograms); `routine_show` returns each exercise's
    `superset` field.
    """
    api = _api()
    return update_routine(
        api,
        _catalog(api),
        name_or_id,
        name=name,
        exercises=exercises,
        is_public=is_public,
        confirm=confirm,
    )


@mcp.tool()
def routine_delete(name_or_id: str, confirm: bool = False) -> dict[str, Any]:
    """Delete a routine by name or id (dry-run unless confirm=true).

    Deletion cannot be undone in this tool. The preview names exactly which
    routine would go, so check it before confirming.
    """
    api = _api()
    return delete_routine(api, name_or_id, confirm=confirm)


@mcp.tool()
def schedule_get(from_date: str, to_date: str, unit: str = "kg") -> dict[str, Any]:
    """Scheduled workouts between two dates, grouped by day.

    Read-only. Dates are ``yyyy-MM-dd``. Each workout carries the id used by
    `schedule_move_workout` / `schedule_remove_workout`, the routine name and
    whether it is completed or skipped.
    """
    return list_scheduled(_api(), from_date, to_date, unit=unit)


@mcp.tool()
def schedule_week() -> dict[str, Any]:
    """The recurring weekly template: what each weekday is set to.

    Read-only. A day is REST, a USER_PRESET (with the routine id the app will
    run) or GENERATED_WORKOUT (from a Liftoff plan).
    """
    return week_schedule(_api())


@mcp.tool()
def schedule_add_workout(routine: str, date: str, confirm: bool = False) -> dict[str, Any]:
    """Put a saved routine on a date (dry-run unless confirm=true).

    `routine` is a routine name or id; `date` is yyyy-MM-dd. This creates a
    concrete scheduled workout, which is what the calendar shows. Nothing is
    written until the call is repeated with confirm=true.
    """
    api = _api()
    preset = find_preset(api.presets(), routine)
    day = check_date(date)
    preview = {
        "routine": preset.get("name"),
        "routine_id": preset.get("id"),
        "date": day,
    }
    if not confirm:
        return {
            "dry_run": True,
            "would_schedule": preview,
            "note": "Nothing was written. Call again with confirm=true to schedule it.",
        }
    scheduled = add_workout(api, str(preset.get("id")), day)
    return {"dry_run": False, "scheduled": scheduled}


@mcp.tool()
def schedule_add_one_off(
    date: str,
    workout_name: str,
    exercises: list[dict[str, Any]],
    duration_minutes: int = 50,
    type_of_workout: str = "FULL_BODY",
    complexity: str = "INTERMEDIATE",
    tags: list[str] | None = None,
    equipment: list[str] | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Add a one-off workout to the calendar without saving a routine.

    `exercises` is a list like::

        {"name": "Hex Bar Deadlift",
         "sets": [{"weight_kg": 150, "reps": 3}, ...]}

    Bodyweight work can omit the weight (it is sent as 0 kg). Mobility work
    uses ``{"duration_s": 60}``. This is the right tool for an ad-hoc session;
    it does not appear in the routine list. Nothing is written until the call
    is repeated with confirm=true.
    """
    api = _api()
    catalog = Catalog.from_api(api)
    resolved: list[dict[str, Any]] = []
    for item in exercises:
        reference = item.get("exercise_id") or item.get("name")
        if not reference:
            raise ValueError("Each exercise needs a `name` or `exercise_id`.")
        exercise = catalog.by_id(str(reference)) if item.get("exercise_id") else None
        if exercise is None:
            exercise = catalog.resolve(str(item.get("name") or reference))
        resolved.append(
            {
                "exercise_id": exercise.exercise_id,
                "name": exercise.name,
                "type": exercise.code,
                "sets": item.get("sets") or [],
            }
        )

    payload = build_one_off_payload(
        date,
        workout_name,
        resolved,
        duration_minutes=duration_minutes,
        type_of_workout=type_of_workout,
        complexity=complexity,
        tags=tags,
        equipment=equipment,
    )
    preview = {
        "date": payload["date"],
        "workout_name": payload["workoutName"],
        "duration_minutes": payload["workout"]["duration"],
        "type_of_workout": payload["workout"]["typeOfWorkout"],
        "exercises": [
            {"name": item["name"], "sets": item["sets"]} for item in resolved
        ],
    }
    if not confirm:
        return {
            "dry_run": True,
            "would_schedule": preview,
            "note": "Nothing was written. Call again with confirm=true to schedule it.",
        }
    created = add_one_off(api, payload)
    return {"dry_run": False, "scheduled": created}


@mcp.tool()
def schedule_move_workout(
    scheduled_workout_id: str, date: str, confirm: bool = False
) -> dict[str, Any]:
    """Move a scheduled workout to another date (dry-run unless confirm=true)."""
    day = check_date(date)
    preview = {"scheduled_workout_id": scheduled_workout_id, "date": day}
    if not confirm:
        return {
            "dry_run": True,
            "would_move": preview,
            "note": "Nothing was written. Call again with confirm=true to move it.",
        }
    moved = move_workout(_api(), scheduled_workout_id, day)
    return {"dry_run": False, "moved": moved}


@mcp.tool()
def schedule_remove_workout(
    scheduled_workout_id: str, confirm: bool = False
) -> dict[str, Any]:
    """Remove a scheduled workout by id (dry-run unless confirm=true)."""
    if not confirm:
        return {
            "dry_run": True,
            "would_remove": {"scheduled_workout_id": scheduled_workout_id},
            "note": "Nothing was deleted. Call again with confirm=true to remove it.",
        }
    removed = remove_workout(_api(), scheduled_workout_id)
    return {"dry_run": False, "removed": removed}


@mcp.tool()
def schedule_set_week(
    days: list[dict[str, Any]], time_zone: str = "Europe/London", confirm: bool = False
) -> dict[str, Any]:
    """Set the recurring weekly template (dry-run unless confirm=true).

    `days` is a list of entries like::

        {"day_index": 1, "type": "USER_PRESET", "routine": "Full Body A"}
        {"day_index": 4, "type": "REST"}

    ``day_index`` is 0-6 with 0 = Sunday. ``type`` is USER_PRESET, REST or
    GENERATED_WORKOUT. A USER_PRESET needs ``routine`` (name or id). The app
    reads the latest entry per weekday, so send one entry per day you change.
    Nothing is written until the call is repeated with confirm=true.
    """
    api = _api()
    presets = api.presets()
    resolved: list[dict[str, Any]] = []
    for day in days:
        item = dict(day)
        if str(item.get("type", "REST")).upper() == "USER_PRESET":
            reference = item.get("routine") or item.get("routine_id")
            if not reference:
                raise ValueError("A USER_PRESET day needs a `routine` name or id.")
            preset = find_preset(presets, str(reference))
            item["routine_id"] = preset.get("id")
            item["routine"] = preset.get("name")
        resolved.append(item)

    payload = build_week_payload(resolved, time_zone)
    if not confirm:
        return {
            "dry_run": True,
            "would_set": payload,
            "resolved_days": [
                {
                    "day_index": day.get("day_index"),
                    "type": str(day.get("type", "REST")).upper(),
                    "routine": day.get("routine"),
                    "routine_id": day.get("routine_id"),
                }
                for day in resolved
            ],
            "note": "Nothing was written. Call again with confirm=true to set it.",
        }
    updated = edit_week(api, resolved, time_zone)
    return {"dry_run": False, "week": updated}


@mcp.tool()
def schedule_update_workout(
    scheduled_workout_id: str,
    unit: str = "kg",
    removed: list[dict[str, Any]] | None = None,
    swapped: list[dict[str, Any]] | None = None,
    edits: list[dict[str, Any]] | None = None,
    added: list[dict[str, Any]] | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Edit the exercises inside a scheduled workout (dry-run unless confirmed).

    This is the low-level session editor. Each entry uses the app's own shape:
    ``removed``: {sectionIndex, exerciseIndex}; ``swapped``: {sectionIndex,
    exerciseIndex, exerciseId}; ``edits``: {sectionIndex, exerciseIndex,
    exerciseId, sets[]}; ``added``: {sectionIndex, exerciseId}. Sets use
    {setIndex, setType, inputOne, inputTwo}.
    """
    payload = build_update_payload(
        scheduled_workout_id,
        removed=removed,
        swapped=swapped,
        edits=edits,
        added=added,
        unit=unit,
    )
    if not confirm:
        return {
            "dry_run": True,
            "would_update": payload,
            "note": "Nothing was written. Call again with confirm=true to apply it.",
        }
    updated = update_workout(_api(), payload)
    return {"dry_run": False, "updated": updated}


@mcp.tool()
def plan_start(
    goal: str,
    styles: list[str],
    available_days: list[int],
    workouts_per_week: int,
    focus_muscles: list[str] | None = None,
    equipment: list[str] | None = None,
    workout_duration_minutes: int = 60,
    complexity: str = "INTERMEDIATE",
    location: str = "LARGE_GYM",
    unit: str = "kg",
    confirm: bool = False,
) -> dict[str, Any]:
    """Generate a Liftoff training plan (dry-run unless confirm=true).

    goal: BECOME_STRONGER | BUILD_MUSCLE | LOSE_WEIGHT | GET_TONED.
    styles: BODYBUILDING | POWERLIFTING | CALISTHENICS | CIRCUIT_TRAINING |
    HIIT | STRETCHING. available_days: 0-6 (0 = Sunday). This creates new
    workouts and a schedule; it does not use your saved routines.
    """
    payload = build_plan_payload(
        goal=goal,
        styles=styles,
        available_days=available_days,
        workouts_per_week=workouts_per_week,
        focus_muscles=focus_muscles or [],
        equipment=equipment or [],
        workout_duration_minutes=workout_duration_minutes,
        complexity=complexity,
        location=location,
        unit=unit,
    )
    if not confirm:
        return {
            "dry_run": True,
            "would_start": payload,
            "note": "Nothing was written. Call again with confirm=true to generate the plan.",
        }
    started = start_plan(_api(), payload)
    return {"dry_run": False, "plan": started}


@mcp.tool()
def plan_edit(
    plan_id: str, changes: dict[str, Any], unit: str = "kg", confirm: bool = False
) -> dict[str, Any]:
    """Edit an existing generated plan (dry-run unless confirm=true)."""
    if not confirm:
        return {
            "dry_run": True,
            "would_edit": {"plan_id": plan_id, "changes": changes, "unit": unit},
            "note": "Nothing was written. Call again with confirm=true to edit it.",
        }
    updated = edit_plan(_api(), plan_id, changes, unit=unit)
    return {"dry_run": False, "plan": updated}


@mcp.tool()
def plan_delete(plan_id: str, confirm: bool = False) -> dict[str, Any]:
    """Delete a generated plan by id (dry-run unless confirm=true)."""
    if not confirm:
        return {
            "dry_run": True,
            "would_delete": {"plan_id": plan_id},
            "note": "Nothing was deleted. Call again with confirm=true to delete it.",
        }
    deleted = delete_plan(_api(), plan_id)
    return {"dry_run": False, "deleted": deleted}


def main() -> None:
    # `liftoff-mcp auth <cmd>` is the login path; hand it to the auth command
    # before argparse treats "auth" as an unknown server argument.
    if len(sys.argv) > 1 and sys.argv[1] == "auth":
        from .auth import main as auth_main

        auth_main(sys.argv[2:])
        return

    # httpx logs every request at INFO; that is noise on the stdio transport.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(
        prog="liftoff-mcp",
        description="Liftoff MCP server: routines and workouts in kilograms (stdio by default).",
    )
    parser.add_argument(
        "--transport",
        default=os.environ.get("LIFTOFF_MCP_TRANSPORT", "stdio"),
        choices=["stdio", "streamable-http", "sse"],
    )
    parser.add_argument("--host", default=os.environ.get("LIFTOFF_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("LIFTOFF_MCP_PORT", "8766")))
    args = parser.parse_args()

    if args.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport=args.transport, host=args.host, port=args.port, stateless_http=True)


if __name__ == "__main__":
    main()
