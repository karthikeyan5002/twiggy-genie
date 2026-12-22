from __future__ import annotations

import pytest

from api.domain.errors import DomainError
from api.domain.eta import calculate_eta_minutes, resolve_user_location
from api.domain.rules import (
    check_allergens,
    check_budget_warning,
    check_diet,
    check_quantity,
    check_restaurant_open,
    check_single_restaurant,
    normalize_allergens,
    requires_high_value_ack,
)


class TestDietRules:
    @pytest.mark.parametrize(
        "diet,veg_type,jain_friendly,allowed",
        [
            # veg
            ("veg", "veg", False, True),
            ("veg", "veg", True, True),
            ("veg", "egg", False, False),
            ("veg", "nonveg", False, False),
            # jain
            ("jain", "veg", True, True),
            ("jain", "veg", False, False),
            ("jain", "egg", False, False),
            ("jain", "nonveg", False, False),
            # eggetarian
            ("eggetarian", "veg", False, True),
            ("eggetarian", "veg", True, True),
            ("eggetarian", "egg", False, True),
            ("eggetarian", "nonveg", False, False),
            # nonveg
            ("nonveg", "veg", False, True),
            ("nonveg", "veg", True, True),
            ("nonveg", "egg", False, True),
            ("nonveg", "nonveg", False, True),
        ],
    )
    def test_diet_allow_list_matrix(
        self, diet: str, veg_type: str, jain_friendly: bool, allowed: bool
    ) -> None:
        if allowed:
            check_diet(diet, veg_type, jain_friendly, "Test Dish")
        else:
            with pytest.raises(DomainError) as exc:
                check_diet(diet, veg_type, jain_friendly, "Test Dish")
            assert exc.value.code == "DIET_VIOLATION"
            assert exc.value.rule == f"diet:{diet}"


class TestAllergenRules:
    @pytest.mark.parametrize(
        "allergen",
        ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"],
    )
    def test_each_canonical_allergen_is_blocked(self, allergen: str) -> None:
        with pytest.raises(DomainError) as exc:
            check_allergens([allergen], [allergen], "Dish")
        assert exc.value.code == "ALLERGEN_CONFLICT"
        assert allergen in exc.value.rule

    @pytest.mark.parametrize(
        "synonym,dish_allergen",
        [
            ("nuts", "peanut"),
            ("nuts", "tree_nut"),
            ("peanuts", "peanut"),
            ("cashew", "tree_nut"),
            ("almond", "tree_nut"),
            ("milk", "dairy"),
            ("lactose", "dairy"),
            ("paneer", "dairy"),
            ("prawn", "shellfish"),
            ("shrimp", "shellfish"),
            ("wheat", "gluten"),
            ("soya", "soy"),
            ("eggs", "egg"),
        ],
    )
    def test_allergen_synonyms_block_conflicts(self, synonym: str, dish_allergen: str) -> None:
        with pytest.raises(DomainError) as exc:
            check_allergens([synonym], [dish_allergen], "Dish")
        assert exc.value.code == "ALLERGEN_CONFLICT"

    def test_unknown_allergen_like_sesame_is_flagged_never_assumed_safe(self) -> None:
        norm = normalize_allergens(["sesame"])
        assert "sesame" in norm.unverifiable
        with pytest.raises(DomainError) as exc:
            check_allergens(["sesame"], [], "Clean Looking Dish")
        assert exc.value.code == "UNVERIFIABLE_ALLERGEN"
        assert "sesame" in exc.value.rule

    def test_safe_dish_passes_known_allergen_check(self) -> None:
        check_allergens(["peanut", "shellfish"], ["dairy", "gluten"], "Safe Dish")


class TestCommerceAndQuantityRules:
    def test_closed_restaurant_refused(self) -> None:
        with pytest.raises(DomainError) as exc:
            check_restaurant_open(False, "Closed Place")
        assert exc.value.code == "RESTAURANT_CLOSED"

    def test_open_restaurant_allowed(self) -> None:
        check_restaurant_open(True, "Open Place")

    def test_multiple_restaurants_in_cart_refused(self) -> None:
        with pytest.raises(DomainError) as exc:
            check_single_restaurant("R001", "R002")
        assert exc.value.code == "MULTIPLE_RESTAURANTS"

    def test_high_value_threshold_above_2000(self) -> None:
        assert not requires_high_value_ack(2000)
        assert requires_high_value_ack(2001)

    @pytest.mark.parametrize("bad_qty", [0, -1, -50, 51, 10000])
    def test_invalid_quantities_refused(self, bad_qty: int) -> None:
        with pytest.raises(DomainError) as exc:
            check_quantity(bad_qty)
        assert exc.value.code == "INVALID_QUANTITY"

    def test_budget_warning_handles_zero_and_overage(self) -> None:
        assert not check_budget_warning(300, None)
        assert not check_budget_warning(300, 0)
        assert not check_budget_warning(300, 300)
        assert check_budget_warning(301, 300)

    def test_eta_uses_city_centre_default_and_30_kmh(self) -> None:
        lat, lng = resolve_user_location("Bengaluru")
        eta, dist = calculate_eta_minutes(10, lat + 0.045, lng, lat, lng)
        assert dist > 4.0
        # 5 km at 30 km/h = 10 min travel + 10 min prep = 20 min
        assert 19 <= eta <= 22
