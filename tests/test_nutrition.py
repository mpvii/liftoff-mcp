from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from liftoff_mcp import nutrition

SALMON = {
    "id": "food-salmon",
    "name": "Breaded Salmon",
    "brand": "",
    "foodCategory": "Seafood",
    "calories": 233,
    "protein": 16.67,
    "carbs": 12,
    "fat": 13.33,
    "fiber": 0.67,
    "saturatedFat": 3.33,
    "transFat": 0,
    "micronutrients": {"iron": 0},
    "foodPortions": [{"label": "1 serving (150g)", "gramWeight": 150}],
    "photoUrl": None,
    "isCustom": False,
}


class FakeAPI:
    def __init__(self, *, query_result=None, mutate_result=None) -> None:
        self.query_result = query_result
        self.mutate_result = mutate_result
        self.queries: list[tuple[str, object]] = []
        self.mutations: list[tuple[str, object, dict]] = []

    def query(self, procedure: str, value=None):
        self.queries.append((procedure, value))
        return self.query_result

    def mutate(self, procedure: str, value, **kwargs):
        self.mutations.append((procedure, value, kwargs))
        return self.mutate_result


def test_resolve_time_zone_and_date() -> None:
    assert nutrition.resolve_time_zone("Europe/London") == "Europe/London"
    with pytest.raises(ValueError, match="Unknown time zone"):
        nutrition.resolve_time_zone("Mars/Olympus")

    assert nutrition.resolve_date("2026-12-02", "Europe/London") == "2026-12-02"
    today = datetime.now(ZoneInfo("Europe/London")).date().isoformat()
    assert nutrition.resolve_date(None, "Europe/London") == today
    assert nutrition.resolve_date("today", "Europe/London") == today
    with pytest.raises(ValueError, match="yyyy-MM-dd"):
        nutrition.resolve_date("02/12/2026", "Europe/London")


def test_day_query_uses_local_midnight() -> None:
    assert nutrition.day_query("2026-12-02", "Europe/London") == {
        "date": "2026-12-02T00:00:00.000Z",
        "timeZone": "Europe/London",
    }
    assert nutrition.day_query("2026-07-01", "Europe/London") == {
        "date": "2026-06-30T23:00:00.000Z",
        "timeZone": "Europe/London",
    }
    assert nutrition.day_query("2026-12-02", "America/New_York") == {
        "date": "2026-12-02T05:00:00.000Z",
        "timeZone": "America/New_York",
    }


def test_normalise_meal_aliases_and_inference() -> None:
    assert nutrition.normalise_meal("Breakfast") == "BREAKFAST"
    assert nutrition.normalise_meal("snacks") == "SNACK"
    assert nutrition.normalise_meal("other") == "UNCATEGORIZED"
    with pytest.raises(ValueError, match="Meal must be"):
        nutrition.normalise_meal("brunch")

    assert nutrition.normalise_meal(None, now=datetime(2026, 12, 2, 9)) == "BREAKFAST"
    assert nutrition.normalise_meal(None, now=datetime(2026, 12, 2, 12)) == "LUNCH"
    assert nutrition.normalise_meal(None, now=datetime(2026, 12, 2, 18)) == "DINNER"
    assert nutrition.normalise_meal(None, now=datetime(2026, 12, 2, 22)) == "SNACK"


def test_food_grams() -> None:
    assert nutrition.default_grams(SALMON) == 150
    assert nutrition.food_grams(SALMON) == 150
    assert nutrition.food_grams(SALMON, grams=200) == 200
    assert nutrition.food_grams(SALMON, servings=2) == 300
    assert nutrition.food_grams({"name": "Water"}) == 100
    with pytest.raises(ValueError, match="not both"):
        nutrition.food_grams(SALMON, grams=1, servings=1)
    with pytest.raises(ValueError, match="greater than zero"):
        nutrition.food_grams(SALMON, grams=0)


def test_find_food_by_id_name_and_substring() -> None:
    foods = [
        SALMON,
        {"id": "food-milk-1", "name": "Milk", "brand": "Aldi"},
        {"id": "food-milk-2", "name": "Milk", "brand": "Tesco"},
    ]
    assert nutrition.find_food(foods, "food-salmon")["name"] == "Breaded Salmon"
    assert nutrition.find_food(foods, "breaded salmon")["id"] == "food-salmon"
    assert nutrition.find_food(foods, "salmon")["id"] == "food-salmon"
    assert nutrition.find_food(foods, "aldi milk")["id"] == "food-milk-1"
    with pytest.raises(ValueError, match="more than one food"):
        nutrition.find_food(foods, "milk")
    with pytest.raises(ValueError, match="No saved food"):
        nutrition.find_food(foods, "steak")


def test_build_food_log_scales_from_per_100g() -> None:
    payload = nutrition.build_food_log(SALMON, meal="DINNER", grams=150)
    assert payload["foodId"] == "food-salmon"
    assert payload["name"] == "Breaded Salmon"
    assert payload["mealType"] == "DINNER"
    assert payload["servingSize"] == 150
    assert payload["servingUnit"] == "g"
    assert payload["calories"] == pytest.approx(349.5, abs=0.01)
    assert payload["protein"] == pytest.approx(25.01, abs=0.01)
    assert payload["carbs"] == 18
    assert payload["fat"] == pytest.approx(20.0, abs=0.01)
    assert payload["fiber"] == pytest.approx(1.0, abs=0.01)
    assert payload["foodPortions"] == SALMON["foodPortions"]
    assert payload["micronutrients"] == {"iron": 0}

    two = nutrition.build_food_log(SALMON, meal="SNACK", servings=2)
    assert two["servingSize"] == 300
    assert two["calories"] == pytest.approx(699.0, abs=0.01)


def test_build_manual_log_and_validation() -> None:
    payload = nutrition.build_manual_log(
        name="Porridge",
        meal="BREAKFAST",
        calories=350,
        protein_g=12,
        carbs_g=55,
        fat_g=8,
        fiber_g=7,
        brand="",
        serving_size=1,
        serving_unit="bowl",
    )
    assert payload == {
        "name": "Porridge",
        "brand": "",
        "servingSize": 1,
        "servingUnit": "bowl",
        "provider": "MANUAL",
        "mealType": "BREAKFAST",
        "calories": 350,
        "protein": 12,
        "carbs": 55,
        "fat": 8,
        "fiber": 7,
        "saturatedFat": 0,
        "transFat": 0,
    }
    with pytest.raises(ValueError, match="needs a name"):
        nutrition.build_manual_log(
            name="", meal="SNACK", calories=1, protein_g=1, carbs_g=1, fat_g=1
        )
    with pytest.raises(ValueError, match="cannot be negative"):
        nutrition.build_manual_log(
            name="X", meal="SNACK", calories=-1, protein_g=1, carbs_g=1, fat_g=1
        )
    with pytest.raises(ValueError, match="serving_size"):
        nutrition.build_manual_log(
            name="X", meal="SNACK", calories=1, protein_g=1, carbs_g=1, fat_g=1,
            serving_size=0,
        )


def test_build_custom_food_scales_to_the_serving() -> None:
    """Liftoff divides the payload macros by servingSize/100, so send the
    serving's amounts: 100 kcal per 100 g at a 30 g serving is 30 kcal."""
    payload = nutrition.build_custom_food(
        name="Test Food",
        meal="UNCATEGORIZED",
        calories=100,
        protein_g=10,
        carbs_g=10,
        fat_g=2,
        fiber_g=1,
        saturated_fat_g=0.5,
        serving_grams=30,
    )
    assert payload["servingSize"] == 30
    assert payload["servingUnit"] == "g"
    assert payload["mealType"] == "UNCATEGORIZED"
    assert payload["calories"] == 30
    assert payload["protein"] == 3
    assert payload["carbs"] == 3
    assert payload["fat"] == 0.6
    assert payload["fiber"] == 0.3
    assert payload["saturatedFat"] == 0.15


def test_build_custom_food_at_100g_is_unscaled() -> None:
    payload = nutrition.build_custom_food(
        name="Test Food",
        meal="UNCATEGORIZED",
        calories=100,
        protein_g=10,
        carbs_g=10,
        fat_g=2,
    )
    assert payload["servingSize"] == 100
    assert payload["calories"] == 100
    assert payload["protein"] == 10


def test_build_custom_food_rejects_zero_serving() -> None:
    with pytest.raises(ValueError, match="serving_grams"):
        nutrition.build_custom_food(
            name="X", meal="SNACK", calories=1, protein_g=1, carbs_g=1, fat_g=1,
            serving_grams=0,
        )


def test_build_goal_payload_and_mapping() -> None:
    payload = nutrition.build_goal_payload(
        calories=2750, protein_g=165, carbs_g=320, fat_g=75
    )
    assert payload == {
        "dailyCaloriesGoal": 2750,
        "dailyProteinGoal": 165,
        "dailyCarbsGoal": 320,
        "dailyFatGoal": 75,
    }
    goals = nutrition.goals_from_api(
        {
            "dailyCaloriesGoal": 2750,
            "dailyProteinGoal": 165,
            "dailyCarbsGoal": 320,
            "dailyFatGoal": 75,
        }
    )
    assert goals == {"calories": 2750, "protein_g": 165, "carbs_g": 320, "fat_g": 75}
    with pytest.raises(ValueError, match="positive"):
        nutrition.build_goal_payload(calories=0, protein_g=165, carbs_g=320, fat_g=75)


def test_summarise_day_groups_and_compares_goals() -> None:
    entries = [
        {
            "id": "a",
            "name": "Porridge",
            "mealType": "BREAKFAST",
            "calories": 350,
            "protein": 12,
            "carbs": 55,
            "fat": 8,
            "fiber": 7,
            "saturatedFat": 2,
            "transFat": 0,
            "servingSize": 1,
            "servingUnit": "bowl",
            "loggedAt": "2026-12-02T08:00:00.000Z",
        },
        {
            "id": "b",
            "name": "Breaded Salmon",
            "mealType": "DINNER",
            "calories": 349.5,
            "protein": 25,
            "carbs": 18,
            "fat": 20,
            "fiber": 1,
            "saturatedFat": 5,
            "transFat": 0,
            "servingSize": 150,
            "servingUnit": "g",
            "loggedAt": "2026-12-02T18:00:00.000Z",
        },
    ]
    result = nutrition.summarise_day(
        "2026-12-02",
        "Europe/London",
        entries,
        {
            "dailyCaloriesGoal": 2750,
            "dailyProteinGoal": 165,
            "dailyCarbsGoal": 320,
            "dailyFatGoal": 75,
        },
    )
    assert result["entry_count"] == 2
    assert result["totals"]["calories"] == 699.5
    assert result["totals"]["protein_g"] == 37.0
    assert result["totals"]["fiber_g"] == 8.0
    assert result["remaining"]["calories"] == 2050.5
    assert result["percent_of_goal"]["calories"] == 25.4
    meals = {meal["meal"]: meal for meal in result["meals"]}
    assert meals["BREAKFAST"]["entry_count"] == 1
    assert meals["DINNER"]["totals"]["calories"] == 349.5
    assert meals["LUNCH"]["entry_count"] == 0


def test_remove_food_picks_the_right_procedure() -> None:
    custom = FakeAPI(mutate_result={"success": True})
    assert nutrition.remove_food(custom, {"id": "c1", "isCustom": True}) == {"success": True}
    assert custom.mutations[0][0] == "food.deleteCustomFood"
    assert custom.mutations[0][1] == {"id": "c1"}

    saved = FakeAPI(mutate_result={"success": True})
    nutrition.remove_food(saved, {"id": "s1", "isCustom": False})
    assert saved.mutations[0][0] == "food.unsaveFood"


def test_catalogue_filters_and_limits() -> None:
    api = FakeAPI(query_result=[SALMON, {"id": "milk", "name": "Milk", "brand": "Aldi"}])
    result = nutrition.catalogue(api, query="salmon")
    assert result["count"] == 1
    assert result["foods"][0]["id"] == "food-salmon"
    assert result["foods"][0]["per_100g"]["calories"] == 233

    brand = nutrition.catalogue(api, query="aldi")
    assert brand["foods"][0]["id"] == "milk"

    limited = nutrition.catalogue(api, limit=1)
    assert limited["count"] == 1
    assert limited["total_matches"] == 2


CUSTOM_SAUCE = {
    "id": "food-sauce",
    "name": "Sauce",
    "brand": "Specially Selected",
    "calories": 159,
    "protein": 1.3,
    "carbs": 10,
    "fat": 12.3,
    "fiber": 1.5,
    "saturatedFat": 1.4,
    "transFat": 0,
    "isCustom": True,
    "foodPortions": [{"label": "1 serving (95g)", "gramWeight": 95}],
}


def test_build_update_custom_food_keeps_values_and_scales_to_serving() -> None:
    payload = nutrition.build_update_custom_food(CUSTOM_SAUCE, calories=159)
    assert payload["id"] == "food-sauce"
    assert payload["name"] == "Sauce"
    assert payload["brand"] == "Specially Selected"
    assert payload["servingSize"] == 95
    assert payload["servingUnit"] == "g"
    # Liftoff normalises by servingSize/100, so the payload carries the
    # serving's amounts: per-100 g figures x serving/100.
    assert payload["calories"] == 151.05
    assert payload["protein"] == 1.23
    assert payload["carbs"] == 9.5
    assert payload["fat"] == 11.69
    assert payload["fiber"] == 1.42
    assert payload["saturatedFat"] == 1.33
    assert payload["transFat"] == 0


def test_build_update_custom_food_applies_overrides_and_serving() -> None:
    payload = nutrition.build_update_custom_food(
        CUSTOM_SAUCE, calories=200, protein_g=5, serving_grams=200, brand="Aldi"
    )
    assert payload["servingSize"] == 200
    assert payload["calories"] == 400  # 200 per 100 g x 200 g serving
    assert payload["protein"] == 10  # 5 per 100 g x 2
    assert payload["brand"] == "Aldi"
    assert payload["carbs"] == 20  # kept from the record, scaled x2


def test_build_update_custom_food_refuses_non_custom_and_negative() -> None:
    saved = {**CUSTOM_SAUCE, "isCustom": False}
    with pytest.raises(ValueError, match="custom food"):
        nutrition.build_update_custom_food(saved, calories=100)
    with pytest.raises(ValueError, match="cannot be negative"):
        nutrition.build_update_custom_food(CUSTOM_SAUCE, calories=-1)
    with pytest.raises(ValueError, match="serving_grams"):
        nutrition.build_update_custom_food(CUSTOM_SAUCE, serving_grams=0)


def test_update_custom_food_calls_the_mutation() -> None:
    api = FakeAPI(mutate_result={"food": {"id": "food-sauce", "calories": 159}})
    result = nutrition.update_custom_food(api, {"id": "food-sauce"})
    assert result == {"id": "food-sauce", "calories": 159}
    assert api.mutations[0][0] == "food.updateCustomFood"
    assert api.mutations[0][1] == {"id": "food-sauce"}
