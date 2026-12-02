"""Custom exercises: validation and the createExercise payload.

Liftoff has no readable exercise catalogue, so a movement that the user has
never logged cannot be resolved by name. This module adds one through the
app's own ``fitnessService.createExercise`` mutation, which returns a user
exercise with a generated id that then appears in ``fetchUserExercises``.

Only the fields the mutation requires are exposed; the app supplies its own
defaults for everything else.
"""

from __future__ import annotations

from typing import Any

EXERCISE_TYPES = {"WR", "BR", "WD", "DD", "ND"}


def build_exercise(
    name: str,
    exercise_type: str,
    muscle: str,
    primary_muscles: list[str],
    secondary_muscles: list[str] | None = None,
    equipment: list[str] | None = None,
    difficulty: str = "BEGINNER",
    instructions: str = "",
    image_uri: str = "",
    avatar_uri: str = "",
) -> dict[str, Any]:
    """Build the exact createExercise body, or raise ValueError."""
    clean_name = str(name).strip()
    if not clean_name:
        raise ValueError("An exercise needs a name.")

    code = str(exercise_type).strip().upper()
    if code not in EXERCISE_TYPES:
        allowed = ", ".join(sorted(EXERCISE_TYPES))
        raise ValueError(f"exercise_type must be one of {allowed} (got {exercise_type!r}).")

    if not str(muscle).strip():
        raise ValueError("muscle is required (e.g. Core, Hips, Shoulders).")
    if not primary_muscles:
        raise ValueError("primary_muscles needs at least one muscle.")

    return {
        "name": clean_name,
        "exerciseTypes": code,
        "muscle": str(muscle).strip(),
        "primaryMuscles": [str(m).strip() for m in primary_muscles if str(m).strip()],
        "secondaryMuscles": [str(m).strip() for m in (secondary_muscles or []) if str(m).strip()],
        "equipment": [str(e).strip() for e in (equipment or []) if str(e).strip()],
        "difficulty": str(difficulty).strip() or "BEGINNER",
        "instructions": str(instructions).strip(),
        "imageURI": str(image_uri),
        "avatarURI": str(avatar_uri),
    }
