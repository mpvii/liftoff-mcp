"""Units, ids and exercise-type handling shared by the tools.

Liftoff stores every weight in pounds, converts kilogram input before the API
sees it, and never tells you which unit a number came from. This project's
convention (matching ``repos/other/gym``) is kilograms at the boundary: tools
take and return kg, and pounds only appear as an extra field for reference.
"""

from __future__ import annotations

import os
import re
import string
import time
from dataclasses import dataclass

LB_PER_KG = 2.20462262185

# exerciseTypes is a two-letter code in workouts and sometimes a human label in
# older routines. Both mean the same thing.
LABEL_TO_CODE = {
    "weight & reps": "WR",
    "weight and reps": "WR",
    "assisted": "AB",
    "assistance": "AB",
    "bodyweight & reps": "BR",
    "bodyweight and reps": "BR",
    "added weight": "BR",
    "weight & distance": "WD",
    "weight and distance": "WD",
    "distance & duration": "DD",
    "distance and duration": "DD",
    "no data": "ND",
    "duration": "ND",
}
CODE_TO_LABEL = {
    "WR": "Weight & Reps",
    "AB": "Assisted",
    "BR": "Bodyweight & Reps",
    "WD": "Weight & Distance",
    "DD": "Distance & Duration",
    "ND": "No Data",
}

WEIGHT_CODES = {"WR", "AB", "BR"}
DISTANCE_CODES = {"WD", "DD", "ND"}
SET_TYPES = {"normal", "warmup", "dropset", "failure", "amrap"}


def code(raw: str | None) -> str:
    """Normalise an exerciseTypes value to a two-letter code (default WR)."""
    if not raw:
        return "WR"
    value = str(raw).strip()
    if value.upper() in CODE_TO_LABEL:
        return value.upper()
    return LABEL_TO_CODE.get(value.lower(), "WR")


def kg_to_lb(kg: float) -> float:
    return float(kg) * LB_PER_KG


def lb_to_kg(lb: float) -> float:
    return float(lb) / LB_PER_KG


def kg(value: float, digits: int = 2) -> float:
    return round(float(value), digits)


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(name).lower()).strip()


_CUID_ALPHABET = string.ascii_lowercase + string.digits
_counter = int.from_bytes(os.urandom(2), "big")


def new_cuid() -> str:
    """A cuid1-shaped 25-char id.

    The server assigns its own ids on create; this is for the nested
    ``exerciseCuid`` the create schema requires to be a non-empty string.
    """
    global _counter
    _counter = (_counter + 1) % (36**4)
    timestamp = int(time.time() * 1000)
    base = ""
    n = timestamp
    while n:
        n, r = divmod(n, 36)
        base = _CUID_ALPHABET[r] + base
    fingerprint = "".join(_CUID_ALPHABET[int(os.urandom(1).hex(), 16) % 36] for _ in range(4))
    counter = ""
    n = _counter
    for _ in range(4):
        n, r = divmod(n, 36)
        counter = _CUID_ALPHABET[r] + counter
    random = "".join(_CUID_ALPHABET[int(os.urandom(1).hex(), 16) % 36] for _ in range(8))
    return ("c" + base + counter + fingerprint + random)[:25].ljust(25, "0")


@dataclass
class DecodedSet:
    set_type: str
    input_one: float
    input_two: float

    def as_dict(self, exercise_code: str) -> dict[str, float | str | None]:
        out: dict[str, float | str | None] = {"type": self.set_type}
        if exercise_code in WEIGHT_CODES:
            out["weight_kg"] = kg(lb_to_kg(self.input_one))
            out["weight_lb"] = kg(self.input_one)
            out["reps"] = int(self.input_two)
            if exercise_code == "AB":
                out["assistance_kg"] = out["weight_kg"]
            elif exercise_code == "BR":
                out["added_kg"] = out["weight_kg"]
        elif exercise_code == "WD":
            out["weight_kg"] = kg(lb_to_kg(self.input_one))
            out["distance_km"] = kg(self.input_two)
        elif exercise_code == "DD":
            out["distance_km"] = kg(self.input_one)
            out["duration_s"] = int(self.input_two)
        else:  # ND
            out["duration_s"] = int(self.input_two)
        return out


def encode_set(exercise_code: str, set_input: dict) -> tuple[float, float]:
    """Map a tool-level set onto Liftoff's two generic numeric inputs."""
    if "input_one" in set_input or "input_two" in set_input:
        return float(set_input.get("input_one", 0)), float(set_input.get("input_two", 0))

    if exercise_code in WEIGHT_CODES:
        if "weight_kg" not in set_input and "weight_lb" not in set_input:
            raise ValueError("weight_kg is required for a weight exercise")
        weight = (
            kg_to_lb(set_input["weight_kg"])
            if "weight_kg" in set_input
            else float(set_input["weight_lb"])
        )
        if "reps" not in set_input:
            raise ValueError("reps is required for a weight exercise")
        return weight, float(set_input["reps"])
    if exercise_code == "WD":
        weight = kg_to_lb(set_input.get("weight_kg", 0))
        return weight, float(set_input.get("distance_km", 0))
    if exercise_code == "DD":
        return float(set_input.get("distance_km", 0)), float(set_input.get("duration_s", 0))
    return 0.0, float(set_input.get("duration_s", 0))
