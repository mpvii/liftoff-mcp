"""Resolve an exercise name to the id and type Liftoff expects.

There is no public exercise-catalogue procedure, but everything the user has
ever logged (and every routine entry) carries the catalogue id. That is a
better list than any generic one: it is exactly the exercises they train.
Names are matched loosely so "bench" finds "Incline Dumbbell Bench Press".
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass

from .api import LiftoffAPI
from .units import code as normalise_code
from .units import normalize_name


class AmbiguousExercise(ValueError):
    def __init__(self, query: str, candidates: list[Exercise]) -> None:
        self.query = query
        self.candidates = candidates
        names = ", ".join(e.name for e in candidates[:8])
        super().__init__(f'"{query}" matches several exercises: {names}. Be more specific.')


class UnknownExercise(ValueError):
    def __init__(self, query: str, suggestions: list[Exercise]) -> None:
        self.query = query
        self.suggestions = suggestions
        hint = f" Closest: {', '.join(e.name for e in suggestions[:5])}." if suggestions else ""
        super().__init__(f'No exercise called "{query}" in your Liftoff history.{hint}')


@dataclass(frozen=True)
class Exercise:
    exercise_id: str
    name: str
    code: str

    def as_dict(self) -> dict[str, str]:
        return {"exercise_id": self.exercise_id, "name": self.name, "type": self.code}


class Catalog:
    def __init__(self, entries: list[Exercise]) -> None:
        seen: dict[str, Exercise] = {}
        for entry in entries:
            seen.setdefault(entry.exercise_id, entry)
        self.entries = list(seen.values())

    @classmethod
    def from_api(cls, api: LiftoffAPI) -> Catalog:
        entries: list[Exercise] = []
        for post in api.posts():
            for item in post.get("exerciseData") or []:
                _add(entries, item)
        for preset in api.presets():
            for item in preset.get("exerciseData") or []:
                _add(entries, item)
        for item in api.user_exercises():
            _add(entries, item, id_key="id")
        return cls(entries)

    def by_id(self, exercise_id: str) -> Exercise | None:
        return next((e for e in self.entries if e.exercise_id == exercise_id), None)

    def search(self, query: str, limit: int = 10) -> list[Exercise]:
        needle = normalize_name(query)
        if not needle:
            return []
        scored: list[tuple[float, Exercise]] = []
        words = needle.split()
        for entry in self.entries:
            hay = normalize_name(entry.name)
            hay_words = hay.split()
            score: float | None = None
            if hay == needle:
                score = 0
            elif hay.startswith(needle):
                score = 10 + len(hay) / 100
            elif all(any(w.startswith(q) for w in hay_words) for q in words):
                score = 20 + len(hay_words) / 100
            elif needle in hay:
                score = 30 + len(hay) / 100
            else:
                ratio = difflib.SequenceMatcher(None, needle, hay).ratio()
                if ratio >= 0.72:
                    score = 40 - ratio
            if score is not None:
                scored.append((score, entry))
        scored.sort(key=lambda pair: (pair[0], len(pair[1].name), pair[1].name))
        return [entry for _, entry in scored[:limit]]

    def resolve(self, query: str) -> Exercise:
        exact = [e for e in self.entries if normalize_name(e.name) == normalize_name(query)]
        if len(exact) == 1:
            return exact[0]
        matches = self.search(query, limit=10)
        if not matches:
            raise UnknownExercise(query, [])
        top = matches[0]
        # A unique exact-prefix winner is safe; a pile of equally good matches is not.
        runners_up = [e for e in matches[1:] if normalize_name(e.name) != normalize_name(top.name)]
        if runners_up and normalize_name(runners_up[0].name).startswith(normalize_name(query)):
            near = [e for e in matches if normalize_name(e.name).startswith(normalize_name(query))]
            if len({e.exercise_id for e in near}) > 1:
                raise AmbiguousExercise(query, near)
        return top


def _add(entries: list[Exercise], item: dict, id_key: str = "exerciseId") -> None:
    exercise_id = item.get(id_key) or item.get("id")
    name = item.get("exerciseName") or item.get("name")
    if not exercise_id or not name:
        return
    entries.append(
        Exercise(
            exercise_id=str(exercise_id),
            name=str(name),
            code=normalise_code(item.get("exerciseTypes")),
        )
    )
