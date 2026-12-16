"""Routine (preset) payloads: build, decode and summarise."""

from __future__ import annotations

from typing import Any

from .api import LiftoffAPI
from .catalog import Catalog, Exercise
from .units import (
    DecodedSet,
    encode_set,
    kg,
    lb_to_kg,
    new_cuid,
)
from .units import (
    code as normalise_code,
)


def resolve_exercise(catalog: Catalog, item: dict[str, Any]) -> Exercise:
    exercise_id = item.get("exercise_id") or item.get("id")
    if exercise_id:
        found = catalog.by_id(str(exercise_id))
        if found is None:
            raise ValueError(f'Unknown exercise_id "{exercise_id}"')
        return found
    name = item.get("exercise") or item.get("name")
    if not name:
        raise ValueError("Each exercise needs an `exercise` name or an `exercise_id`.")
    return catalog.resolve(str(name))


def build_preset(
    catalog: Catalog,
    name: str,
    exercises: list[dict[str, Any]],
    is_public: bool = False,
    folder_id: str | None = None,
) -> dict[str, Any]:
    """Build the exact createPreset body from tool-level (kg) input."""
    if not str(name).strip():
        raise ValueError("A routine needs a name.")
    if not exercises:
        raise ValueError("A routine needs at least one exercise.")

    exercise_data: list[dict[str, Any]] = []
    for index, item in enumerate(exercises):
        exercise = resolve_exercise(catalog, item)
        raw_superset = item.get("superset")
        if raw_superset is None:
            superset = None
        elif not isinstance(raw_superset, str):
            raise ValueError(f'"{exercise.name}" superset must be a non-empty string or null.')
        else:
            superset = raw_superset.strip()
            if not superset:
                raise ValueError(f'"{exercise.name}" superset must not be blank.')
        raw_sets = item.get("sets")
        if not raw_sets:
            raise ValueError(f'"{exercise.name}" has no sets.')
        sets_data = []
        for set_index, raw in enumerate(raw_sets):
            if not isinstance(raw, dict):
                raise ValueError("Each set must be an object, e.g. {weight_kg: 80, reps: 8}")
            try:
                input_one, input_two = encode_set(exercise.code, raw)
            except ValueError as exc:
                raise ValueError(f'"{exercise.name}" set {set_index + 1}: {exc}') from None
            set_type = str(raw.get("type") or "normal").lower()
            sets_data.append(
                {
                    "setIndex": set_index,
                    "setType": set_type,
                    "inputOne": input_one,
                    "inputTwo": input_two,
                }
            )
        exercise_data.append(
            {
                "exerciseIndex": index,
                "exerciseName": exercise.name,
                "exerciseId": exercise.exercise_id,
                "exerciseTypes": exercise.code,
                "superset": superset,
                "exerciseCuid": new_cuid(),
                "marketExerciseCuid": None,
                "exerciseNotes": item.get("notes"),
                "overrideWeightUnit": None,
                "setsData": sets_data,
            }
        )

    payload: dict[str, Any] = {
        "id": new_cuid(),
        "name": str(name).strip(),
        "isPublic": bool(is_public),
        "exerciseData": exercise_data,
    }
    if folder_id:
        payload["folderId"] = str(folder_id)
    return payload


def summarise_preset(preset: dict[str, Any], include_sets: bool = True) -> dict[str, Any]:
    exercises = []
    total_sets = 0
    for item in preset.get("exerciseData") or []:
        exercise_code = normalise_code(item.get("exerciseTypes"))
        sets = [_decode(s, exercise_code) for s in item.get("setsData") or []]
        total_sets += len(sets)
        entry: dict[str, Any] = {
            "name": item.get("exerciseName"),
            "exercise_id": item.get("exerciseId"),
            "type": exercise_code,
            "superset": item.get("superset"),
            "set_count": len(sets),
        }
        if include_sets:
            entry["sets"] = sets
        exercises.append(entry)
    return {
        "id": preset.get("id"),
        "name": preset.get("name"),
        "is_public": bool(preset.get("isPublic")),
        "exercise_count": len(exercises),
        "set_count": total_sets,
        "exercises": exercises,
    }


def _decode(raw: dict[str, Any], exercise_code: str) -> dict[str, Any]:
    decoded = DecodedSet(
        set_type=str(raw.get("setType") or "normal"),
        input_one=float(raw.get("inputOne") or 0),
        input_two=float(raw.get("inputTwo") or 0),
    )
    out = {"index": raw.get("setIndex")}
    out.update(decoded.as_dict(exercise_code))
    return out


def find_preset(presets: list[dict[str, Any]], name_or_id: str) -> dict[str, Any]:
    needle = str(name_or_id).strip()
    by_id = [p for p in presets if p.get("id") == needle]
    if len(by_id) == 1:
        return by_id[0]
    exact = [p for p in presets if str(p.get("name", "")).strip().lower() == needle.lower()]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        ids = ", ".join(str(p.get("id")) for p in exact)
        raise ValueError(f'Several routines are called "{needle}" ({ids}). Use the id instead.')
    partial = [p for p in presets if needle.lower() in str(p.get("name", "")).lower()]
    if len(partial) == 1:
        return partial[0]
    if not partial:
        names = ", ".join(str(p.get("name")) for p in presets) or "none"
        raise ValueError(f'No routine matches "{needle}". You have: {names}.')
    names = ", ".join(str(p.get("name")) for p in partial)
    raise ValueError(f'"{needle}" is ambiguous: {names}. Use the id instead.')


def create_routine(
    api: LiftoffAPI,
    catalog: Catalog,
    name: str,
    exercises: list[dict[str, Any]],
    is_public: bool = False,
    confirm: bool = False,
) -> dict[str, Any]:
    payload = build_preset(catalog, name, exercises, is_public=is_public)
    preview = summarise_preset(payload)
    duplicates = [
        p for p in api.presets() if str(p.get("name", "")).lower() == payload["name"].lower()
    ]
    if not confirm:
        return {
            "dry_run": True,
            "would_create": preview,
            "duplicate_names": [p.get("id") for p in duplicates],
            "note": "Nothing was written. Call again with confirm=true to create this routine.",
        }
    created = api.create_preset(payload)
    return {
        "dry_run": False,
        "created": summarise_preset(created if created.get("exerciseData") else preview),
    }


def update_routine(
    api: LiftoffAPI,
    catalog: Catalog,
    name_or_id: str,
    name: str | None = None,
    exercises: list[dict[str, Any]] | None = None,
    is_public: bool | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    existing = find_preset(api.presets(), name_or_id)
    target_name = name or str(existing.get("name"))
    target_public = bool(existing.get("isPublic")) if is_public is None else bool(is_public)
    if exercises is None:
        raise ValueError(
            "editPreset replaces the whole routine, so `exercises` is required. "
            "Read it with routine_show, change what you need, and pass the full list."
        )
    payload = build_preset(catalog, target_name, exercises, is_public=target_public)
    payload["id"] = existing["id"]
    payload["folderId"] = existing.get("folderId")
    preview = summarise_preset(payload)
    if not confirm:
        return {
            "dry_run": True,
            "would_replace": preview,
            "existing_id": existing.get("id"),
            "note": "Nothing was written. Call again with confirm=true to replace it.",
        }
    updated = api.edit_preset(payload)
    return {
        "dry_run": False,
        "updated": summarise_preset(updated if updated.get("exerciseData") else preview),
    }


def delete_routine(api: LiftoffAPI, name_or_id: str, confirm: bool = False) -> dict[str, Any]:
    existing = find_preset(api.presets(), name_or_id)
    preview = {"id": existing.get("id"), "name": existing.get("name")}
    if not confirm:
        return {
            "dry_run": True,
            "would_delete": preview,
            "note": "Nothing was deleted. Call again with confirm=true to delete it.",
        }
    deleted = api.delete_preset(str(existing["id"]))
    return {
        "dry_run": False,
        "deleted": {
            "id": deleted.get("id", existing.get("id")),
            "name": deleted.get("name", existing.get("name")),
        },
    }


def total_volume_kg(preset: dict[str, Any]) -> float:
    total = 0.0
    for item in preset.get("exerciseData") or []:
        if normalise_code(item.get("exerciseTypes")) != "WR":
            continue
        for s in item.get("setsData") or []:
            total += lb_to_kg(float(s.get("inputOne") or 0)) * float(s.get("inputTwo") or 0)
    return kg(total)
