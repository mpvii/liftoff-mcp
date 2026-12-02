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
from typing import Any

from mcp.server import MCPServer

from .api import AuthError, LiftoffAPI
from .catalog import Catalog
from .exercises import build_exercise
from .routines import (
    create_routine,
    delete_routine,
    find_preset,
    summarise_preset,
    total_volume_kg,
    update_routine,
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

Typical flow for "make me a push routine with bench 3x8 at 80kg and dips 3x10":
1. `exercises_search` if a name is uncertain.
2. `routine_create` without confirm -> inspect the preview.
3. `routine_create` with confirm=true -> written to Liftoff.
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
    routine and therefore needs the complete exercise list back.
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
    optional exercise-level `notes`. Weights are kilograms.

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
    Set inputs are the same shape as `routine_create` (kilograms).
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


def main() -> None:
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
