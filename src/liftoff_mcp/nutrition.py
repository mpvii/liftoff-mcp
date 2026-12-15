"""Nutrition: the Liftoff food log and macro goals.

The app keeps a food ``catalogue`` (``food.getUserFoods``) whose macros are per
100 g/ml, a dated diary (``food.getFoodLogsByDate``) whose entries carry the
macros for the serving that was eaten, and four daily macro goals
(``food.getMacroGoals`` / ``food.editMacroGoals``).

Writes go through ``food.logFoodItem`` (a snapshot of one food),
``food.deleteFoodLog``, ``food.createCustomFood`` and ``food.editMacroGoals``.
Every write is previewed by the MCP layer unless ``confirm=true``.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, time, timedelta
from datetime import date as date_type
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FOODS = "food.getUserFoods"
FOOD_LOGS_BY_DATE = "food.getFoodLogsByDate"
MACRO_GOALS = "food.getMacroGoals"
LOG_FOOD_ITEM = "food.logFoodItem"
DELETE_FOOD_LOG = "food.deleteFoodLog"
CREATE_CUSTOM_FOOD = "food.createCustomFood"
UPDATE_CUSTOM_FOOD = "food.updateCustomFood"
DELETE_CUSTOM_FOOD = "food.deleteCustomFood"
UNSAVE_FOOD = "food.unsaveFood"
EDIT_MACRO_GOALS = "food.editMacroGoals"

DEFAULT_TIME_ZONE = "Europe/London"
MEAL_TYPES = ("BREAKFAST", "LUNCH", "DINNER", "SNACK", "UNCATEGORIZED")
_MEAL_ALIASES = {
    "BREAKFAST": "BREAKFAST",
    "LUNCH": "LUNCH",
    "DINNER": "DINNER",
    "SNACK": "SNACK",
    "SNACKS": "SNACK",
    "UNCATEGORIZED": "UNCATEGORIZED",
    "OTHER": "UNCATEGORIZED",
    "MEAL": "UNCATEGORIZED",
}

# (Liftoff field, the name this server exposes)
_TOTAL_FIELDS = (
    ("calories", "calories"),
    ("protein", "protein_g"),
    ("carbs", "carbs_g"),
    ("fat", "fat_g"),
    ("fiber", "fiber_g"),
    ("saturatedFat", "saturated_fat_g"),
    ("transFat", "trans_fat_g"),
)
_GOAL_FIELDS = (
    ("calories", "dailyCaloriesGoal"),
    ("protein_g", "dailyProteinGoal"),
    ("carbs_g", "dailyCarbsGoal"),
    ("fat_g", "dailyFatGoal"),
)


def resolve_time_zone(value: str | None = None) -> str:
    """Use the caller's zone, then ``LIFTOFF_TIME_ZONE``, then Europe/London."""
    name = (value or os.environ.get("LIFTOFF_TIME_ZONE") or DEFAULT_TIME_ZONE).strip()
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            f"Unknown time zone {name!r}; use an IANA name like Europe/London."
        ) from exc
    return name


def resolve_date(value: str | None, time_zone: str) -> str:
    """Resolve ``today`` / ``yesterday`` / ``yyyy-MM-dd`` to a date string."""
    zone = ZoneInfo(time_zone)
    today = datetime.now(zone).date()
    text = (value or "today").strip().lower()
    if text == "today":
        return today.isoformat()
    if text == "yesterday":
        return (today - timedelta(days=1)).isoformat()
    try:
        return date_type.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise ValueError(
            f"Expected a date as yyyy-MM-dd, 'today' or 'yesterday' (got {value!r})."
        ) from exc


def day_query(day: str, time_zone: str) -> dict[str, str]:
    """The exact input ``food.getFoodLogsByDate`` takes.

    ``date`` is the start of that day in ``time_zone``, expressed as a UTC
    instant so the API gets the right boundary in summer time and abroad.
    """
    local_start = datetime.combine(
        date_type.fromisoformat(day), time.min, tzinfo=ZoneInfo(time_zone)
    )
    utc_start = local_start.astimezone(UTC)
    return {
        "date": utc_start.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "timeZone": time_zone,
    }


def normalise_meal(
    value: str | None,
    *,
    now: datetime | None = None,
    time_zone: str = DEFAULT_TIME_ZONE,
) -> str:
    """Validate a meal name, or infer one from the local clock."""
    if value is not None and str(value).strip():
        key = str(value).strip().upper().replace("-", "_").replace(" ", "_")
        if key in _MEAL_ALIASES:
            return _MEAL_ALIASES[key]
        raise ValueError(f"Meal must be one of {', '.join(MEAL_TYPES)} (got {value!r}).")
    hour = (now or datetime.now(ZoneInfo(time_zone))).hour
    if hour < 11:
        return "BREAKFAST"
    if hour < 15:
        return "LUNCH"
    if hour < 21:
        return "DINNER"
    return "SNACK"


def _normalise(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def find_food(foods: list[dict[str, Any]], reference: str) -> dict[str, Any]:
    """Resolve a saved food by id or name, refusing to guess between matches."""
    ref = str(reference).strip()
    for food in foods:
        if str(food.get("id")) == ref:
            return food

    exact = [food for food in foods if _normalise(food.get("name")) == _normalise(ref)]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ValueError(_ambiguous(ref, exact))

    needle = _normalise(ref)
    matches = [
        food
        for food in foods
        if needle in _normalise(food.get("name"))
        or needle in _normalise(f"{food.get('brand', '')} {food.get('name', '')}")
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ValueError(
            f"No saved food matches {ref!r}. Check `nutrition_foods`, or pass "
            "explicit macros to `nutrition_log_food`."
        )
    raise ValueError(_ambiguous(ref, matches))


def _ambiguous(reference: str, matches: list[dict[str, Any]]) -> str:
    listed = "; ".join(
        f"{food.get('name')} ({food.get('brand') or 'no brand'}, id {food.get('id')})"
        for food in matches[:8]
    )
    more = "" if len(matches) <= 8 else f" and {len(matches) - 8} more"
    return f"{reference!r} matches more than one food: {listed}{more}. Use the food id."


def default_grams(food: dict[str, Any]) -> float:
    """The food's first portion in grams, or 100 g when it has none."""
    for portion in food.get("foodPortions") or []:
        try:
            grams = float(portion.get("gramWeight"))
        except (TypeError, ValueError):
            continue
        if grams > 0:
            return grams
    return 100.0


def food_grams(
    food: dict[str, Any],
    *,
    grams: float | None = None,
    servings: float | None = None,
) -> float:
    """Pick the amount to log: explicit grams, a number of portions, or one portion."""
    if grams is not None and servings is not None:
        raise ValueError("Pass grams or servings, not both.")
    if grams is not None:
        value = float(grams)
        if value <= 0:
            raise ValueError("grams must be greater than zero.")
        return value
    if servings is not None:
        count = float(servings)
        if count <= 0:
            raise ValueError("servings must be greater than zero.")
        return default_grams(food) * count
    return default_grams(food)


def _number(value: Any) -> float:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return 0.0


def _scale(value: Any, grams: float) -> float:
    return round(_number(value) * grams / 100.0, 2)


def build_food_log(
    food: dict[str, Any],
    *,
    meal: str,
    grams: float | None = None,
    servings: float | None = None,
) -> dict[str, Any]:
    """A ``logFoodItem`` snapshot scaled from per-100 g macros to the serving."""
    amount = food_grams(food, grams=grams, servings=servings)
    payload: dict[str, Any] = {
        "name": food.get("name"),
        "brand": food.get("brand") or "",
        "calories": _scale(food.get("calories"), amount),
        "protein": _scale(food.get("protein"), amount),
        "carbs": _scale(food.get("carbs"), amount),
        "saturatedFat": _scale(food.get("saturatedFat"), amount),
        "transFat": _scale(food.get("transFat"), amount),
        "fat": _scale(food.get("fat"), amount),
        "fiber": _scale(food.get("fiber"), amount),
        "servingSize": round(amount, 2),
        "servingUnit": "g",
        "provider": "MANUAL",
        "mealType": meal,
    }
    if food.get("id"):
        payload["foodId"] = food["id"]
    if food.get("foodCategory"):
        payload["foodCategory"] = food["foodCategory"]
    if food.get("micronutrients"):
        payload["micronutrients"] = food["micronutrients"]
    if food.get("foodPortions"):
        payload["foodPortions"] = food["foodPortions"]
    if food.get("photoUrl"):
        payload["photoUrl"] = food["photoUrl"]
    return payload


def build_manual_log(
    *,
    name: str,
    meal: str,
    calories: float,
    protein_g: float,
    carbs_g: float,
    fat_g: float,
    fiber_g: float = 0,
    saturated_fat_g: float = 0,
    trans_fat_g: float = 0,
    brand: str = "",
    serving_size: float = 1,
    serving_unit: str = "serving",
) -> dict[str, Any]:
    """A ``logFoodItem`` snapshot for food that is not in the saved catalogue."""
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("A manual food needs a name.")
    if float(serving_size) <= 0:
        raise ValueError("serving_size must be greater than zero.")
    values = {
        "calories": calories,
        "protein": protein_g,
        "carbs": carbs_g,
        "fat": fat_g,
        "fiber": fiber_g,
        "saturatedFat": saturated_fat_g,
        "transFat": trans_fat_g,
    }
    for key, value in values.items():
        if float(value) < 0:
            raise ValueError(f"{key} cannot be negative.")
    payload = {
        "name": clean_name,
        "brand": str(brand or ""),
        "servingSize": round(float(serving_size), 2),
        "servingUnit": str(serving_unit or "serving"),
        "provider": "MANUAL",
        "mealType": meal,
    }
    for key, value in values.items():
        payload[key] = round(float(value), 2)
    return payload


def build_custom_food(
    *,
    name: str,
    meal: str,
    calories: float,
    protein_g: float,
    carbs_g: float,
    fat_g: float,
    fiber_g: float = 0,
    saturated_fat_g: float = 0,
    trans_fat_g: float = 0,
    brand: str = "",
    serving_grams: float = 100,
) -> dict[str, Any]:
    """A ``createCustomFood`` payload. Macros are per 100 g, like the catalogue.

    Liftoff reads the macro fields as the amounts for one ``servingSize`` and
    normalises them to per 100 g by dividing by ``servingSize / 100`` (a food
    sent at 159 kcal per 100 g with a 95 g serving came back at 167 kcal per
    100 g, i.e. 159 / 0.95). Scale them to the serving before sending so the
    catalogue stores the per-100 g figures the caller supplied.
    """
    if float(serving_grams) <= 0:
        raise ValueError("serving_grams must be greater than zero.")
    payload = build_manual_log(
        name=name,
        meal=meal,
        calories=calories,
        protein_g=protein_g,
        carbs_g=carbs_g,
        fat_g=fat_g,
        fiber_g=fiber_g,
        saturated_fat_g=saturated_fat_g,
        trans_fat_g=trans_fat_g,
        brand=brand,
        serving_size=serving_grams,
        serving_unit="g",
    )
    factor = float(serving_grams) / 100.0
    for field in (
        "calories",
        "protein",
        "carbs",
        "fat",
        "fiber",
        "saturatedFat",
        "transFat",
    ):
        payload[field] = round(payload[field] * factor, 2)
    return payload


def build_goal_payload(
    *, calories: float, protein_g: float, carbs_g: float, fat_g: float
) -> dict[str, float]:
    """The four daily goals ``food.editMacroGoals`` expects."""
    values = {
        "dailyCaloriesGoal": calories,
        "dailyProteinGoal": protein_g,
        "dailyCarbsGoal": carbs_g,
        "dailyFatGoal": fat_g,
    }
    out: dict[str, float] = {}
    for key, value in values.items():
        number = float(value)
        if number < 0 or (key == "dailyCaloriesGoal" and number == 0):
            raise ValueError(f"{key} must be a positive number.")
        out[key] = round(number, 2)
    return out


def goals_from_api(payload: dict[str, Any] | None) -> dict[str, float]:
    """Map Liftoff's goal field names to the names the tools use."""
    out: dict[str, float] = {}
    for key, api_key in _GOAL_FIELDS:
        value = (payload or {}).get(api_key)
        if value is not None:
            out[key] = _number(value)
    return out


def describe_log(payload: dict[str, Any]) -> dict[str, Any]:
    """A compact, human-readable description of a log payload."""
    amount = payload.get("servingSize")
    unit = payload.get("servingUnit") or ""
    try:
        serving = f"{float(amount):g} {unit}".strip()
    except (TypeError, ValueError):
        serving = f"{amount} {unit}".strip()
    return {
        "name": payload.get("name"),
        "brand": payload.get("brand") or None,
        "meal": payload.get("mealType"),
        "serving": serving,
        "calories": payload.get("calories"),
        "protein_g": payload.get("protein"),
        "carbs_g": payload.get("carbs"),
        "fat_g": payload.get("fat"),
        "fiber_g": payload.get("fiber"),
    }


def summarise_food(food: dict[str, Any]) -> dict[str, Any]:
    """The catalogue view: macros per 100 g and the available portions."""
    portions = []
    for portion in food.get("foodPortions") or []:
        portions.append(
            {
                "label": portion.get("label"),
                "grams": _number(portion.get("gramWeight")),
            }
        )
    return {
        "id": food.get("id"),
        "name": food.get("name"),
        "brand": food.get("brand") or "",
        "is_custom": bool(food.get("isCustom")),
        "per_100g": {label: _number(food.get(field)) for field, label in _TOTAL_FIELDS},
        "portions": portions,
    }


def summarise_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """The diary view of one logged food."""
    return {
        "id": entry.get("id"),
        "food_id": entry.get("foodId"),
        "name": entry.get("name"),
        "brand": entry.get("brand") or "",
        "meal": entry.get("mealType") or "UNCATEGORIZED",
        "calories": _number(entry.get("calories")),
        "protein_g": _number(entry.get("protein")),
        "carbs_g": _number(entry.get("carbs")),
        "fat_g": _number(entry.get("fat")),
        "fiber_g": _number(entry.get("fiber")),
        "saturated_fat_g": _number(entry.get("saturatedFat")),
        "trans_fat_g": _number(entry.get("transFat")),
        "serving_size": entry.get("servingSize"),
        "serving_unit": entry.get("servingUnit"),
        "logged_at": entry.get("loggedAt") or entry.get("consumedAt"),
    }


def totals_for(entries: list[dict[str, Any]]) -> dict[str, float]:
    return {
        label: round(sum(_number(entry.get(field)) for entry in entries), 2)
        for field, label in _TOTAL_FIELDS
    }


def summarise_day(
    day: str,
    time_zone: str,
    entries: list[dict[str, Any]],
    goals_payload: dict[str, Any] | None,
) -> dict[str, Any]:
    """Group a day's entries by meal and compare the totals with the goals."""
    ordered = sorted(entries, key=lambda entry: str(entry.get("loggedAt") or ""))
    meals = []
    for meal in MEAL_TYPES:
        raw_entries = [
            entry
            for entry in ordered
            if (entry.get("mealType") or "UNCATEGORIZED") == meal
        ]
        meals.append(
            {
                "meal": meal,
                "entry_count": len(raw_entries),
                "totals": totals_for(raw_entries),
                "entries": [summarise_entry(entry) for entry in raw_entries],
            }
        )

    totals = totals_for(ordered)
    goals = goals_from_api(goals_payload)
    remaining = {
        key: round(goal - totals.get(key, 0.0), 2)
        for key, goal in goals.items()
    }
    percent = {
        key: round(totals.get(key, 0.0) / goal * 100.0, 1)
        for key, goal in goals.items()
        if goal
    }
    return {
        "date": day,
        "time_zone": time_zone,
        "entry_count": len(ordered),
        "totals": totals,
        "goals": goals,
        "remaining": remaining,
        "percent_of_goal": percent,
        "meals": meals,
    }


def catalogue(
    api: Any,
    *,
    query: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Read and optionally filter the saved-food catalogue."""
    foods = list(api.query(FOODS) or [])
    if query:
        needle = _normalise(query)
        foods = [
            food
            for food in foods
            if needle in _normalise(food.get("name"))
            or needle in _normalise(food.get("brand"))
            or str(food.get("id")) == str(query).strip()
        ]
    foods.sort(key=lambda food: (_normalise(food.get("name")), _normalise(food.get("brand"))))
    size = max(1, min(int(limit), 200))
    shown = [summarise_food(food) for food in foods[:size]]
    return {
        "query": query,
        "count": len(shown),
        "total_matches": len(foods),
        "macros": "per 100 g/ml",
        "foods": shown,
    }


def log_food(api: Any, payload: dict[str, Any]) -> dict[str, Any]:
    return api.mutate(LOG_FOOD_ITEM, payload) or {}


def delete_log(api: Any, entry_id: str) -> dict[str, Any]:
    return api.mutate(DELETE_FOOD_LOG, {"id": str(entry_id)}) or {}


def create_custom_food(api: Any, payload: dict[str, Any]) -> dict[str, Any]:
    result = api.mutate(CREATE_CUSTOM_FOOD, payload) or {}
    return result.get("food", result)


def remove_food(api: Any, food: dict[str, Any]) -> dict[str, Any]:
    """Delete a custom food, or unsave a bookmarked one, depending on its kind."""
    procedure = DELETE_CUSTOM_FOOD if food.get("isCustom") else UNSAVE_FOOD
    return api.mutate(procedure, {"id": food.get("id")}) or {}


def build_update_custom_food(
    food: dict[str, Any],
    *,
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
) -> dict[str, Any]:
    """An ``updateCustomFood`` payload: the existing custom food, with overrides.

    Liftoff replaces the whole food, so every field is filled from the current
    record except the ones passed. Macros are per 100 g, like the catalogue,
    and are scaled to the serving on the way out for the same reason as
    ``build_custom_food``: the API normalises them by ``servingSize / 100``.
    """
    if not food.get("isCustom"):
        raise ValueError(
            "Only a custom food can be edited; a saved catalogue food cannot."
        )
    serving = default_grams(food) if serving_grams is None else float(serving_grams)
    if serving <= 0:
        raise ValueError("serving_grams must be greater than zero.")
    raw = {
        "calories": calories if calories is not None else food.get("calories"),
        "protein": protein_g if protein_g is not None else food.get("protein"),
        "carbs": carbs_g if carbs_g is not None else food.get("carbs"),
        "fat": fat_g if fat_g is not None else food.get("fat"),
        "fiber": fiber_g if fiber_g is not None else food.get("fiber"),
        "saturatedFat": (
            saturated_fat_g if saturated_fat_g is not None else food.get("saturatedFat")
        ),
        "transFat": (
            trans_fat_g if trans_fat_g is not None else food.get("transFat")
        ),
    }
    for key, value in raw.items():
        if float(value) < 0:
            raise ValueError(f"{key} cannot be negative.")
    payload: dict[str, Any] = {
        "id": food.get("id"),
        "name": str(name if name is not None else food.get("name") or "").strip(),
        "brand": str(brand if brand is not None else food.get("brand") or ""),
        "servingSize": round(serving, 2),
        "servingUnit": "g",
    }
    if not payload["name"]:
        raise ValueError("A custom food needs a name.")
    factor = serving / 100.0
    for key, value in raw.items():
        payload[key] = round(float(value) * factor, 2)
    return payload


def update_custom_food(api: Any, payload: dict[str, Any]) -> dict[str, Any]:
    result = api.mutate(UPDATE_CUSTOM_FOOD, payload) or {}
    return result.get("food", result)


def set_goals(api: Any, payload: dict[str, float]) -> dict[str, Any]:
    result = api.mutate(EDIT_MACRO_GOALS, payload) or {}
    return goals_from_api(result)
