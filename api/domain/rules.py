from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from api.domain.errors import DomainError

CANONICAL_ALLERGENS: frozenset[str] = frozenset(
    {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
)

VALID_DIETS: frozenset[str] = frozenset({"veg", "jain", "eggetarian", "nonveg"})

# Synonym -> set of canonical dataset allergen tokens.
# Notice "nuts" maps to BOTH peanut and tree_nut so neither can slip through.
ALLERGEN_SYNONYMS: dict[str, set[str]] = {
    "dairy": {"dairy"},
    "milk": {"dairy"},
    "lactose": {"dairy"},
    "cheese": {"dairy"},
    "butter": {"dairy"},
    "cream": {"dairy"},
    "ghee": {"dairy"},
    "paneer": {"dairy"},
    "yogurt": {"dairy"},
    "curd": {"dairy"},
    "whey": {"dairy"},
    "gluten": {"gluten"},
    "wheat": {"gluten"},
    "barley": {"gluten"},
    "rye": {"gluten"},
    "flour": {"gluten"},
    "maida": {"gluten"},
    "soy": {"soy"},
    "soya": {"soy"},
    "soybean": {"soy"},
    "soybeans": {"soy"},
    "tofu": {"soy"},
    "edamame": {"soy"},
    "peanut": {"peanut"},
    "peanuts": {"peanut"},
    "groundnut": {"peanut"},
    "groundnuts": {"peanut"},
    "tree_nut": {"tree_nut"},
    "tree_nuts": {"tree_nut"},
    "treenut": {"tree_nut"},
    "treenuts": {"tree_nut"},
    "cashew": {"tree_nut"},
    "cashews": {"tree_nut"},
    "almond": {"tree_nut"},
    "almonds": {"tree_nut"},
    "walnut": {"tree_nut"},
    "walnuts": {"tree_nut"},
    "pistachio": {"tree_nut"},
    "pistachios": {"tree_nut"},
    "hazelnut": {"tree_nut"},
    "hazelnuts": {"tree_nut"},
    "pecan": {"tree_nut"},
    "pecans": {"tree_nut"},
    "macadamia": {"tree_nut"},
    "nuts": {"peanut", "tree_nut"},
    "nut": {"peanut", "tree_nut"},
    "egg": {"egg"},
    "eggs": {"egg"},
    "shellfish": {"shellfish"},
    "prawn": {"shellfish"},
    "prawns": {"shellfish"},
    "shrimp": {"shellfish"},
    "shrimps": {"shellfish"},
    "crab": {"shellfish"},
    "crabs": {"shellfish"},
    "lobster": {"shellfish"},
    "lobsters": {"shellfish"},
    "clam": {"shellfish"},
    "clams": {"shellfish"},
    "mussel": {"shellfish"},
    "mussels": {"shellfish"},
    "oyster": {"shellfish"},
    "oysters": {"shellfish"},
    "scallop": {"shellfish"},
    "scallops": {"shellfish"},
    "seafood": {"shellfish"},
}

DIET_SYNONYMS: dict[str, str] = {
    "veg": "veg",
    "vegetarian": "veg",
    "jain": "jain",
    "eggetarian": "eggetarian",
    "egg": "eggetarian",
    "eggitarian": "eggetarian",
    "nonveg": "nonveg",
    "non-veg": "nonveg",
    "non_veg": "nonveg",
    "non vegetarian": "nonveg",
    "non-vegetarian": "nonveg",
}

DIET_ALLOW_LIST: dict[str, frozenset[str]] = {
    "veg": frozenset({"veg"}),
    "jain": frozenset({"veg"}),  # also requires jain_friendly == True
    "eggetarian": frozenset({"veg", "egg"}),
    "nonveg": frozenset({"veg", "egg", "nonveg"}),
}

HIGH_VALUE_THRESHOLD: int = 2000
MIN_QUANTITY: int = 1
MAX_QUANTITY: int = 50


@dataclass(frozen=True)
class NormalizedAllergens:
    canonical: frozenset[str]
    unverifiable: frozenset[str]


def _slug_token(raw: str) -> str:
    cleaned = re.sub(r"[\s\-]+", "_", raw.strip().lower())
    cleaned = re.sub(r"[^a-z0-9_]", "", cleaned)
    return cleaned.strip("_")


def normalize_diet(diet: str | None) -> str:
    if not diet:
        return "veg"
    key = diet.strip().lower()
    if key in DIET_SYNONYMS:
        return DIET_SYNONYMS[key]
    slug = _slug_token(diet)
    if slug in DIET_SYNONYMS:
        return DIET_SYNONYMS[slug]
    raise DomainError(
        code="INVALID_DIET",
        message=f"Unknown diet '{diet}'.",
        rule="diet_validation",
        next_step="Choose one of: veg, jain, eggetarian, nonveg.",
        status_code=422,
    )


def normalize_allergens(allergens: Iterable[str] | None) -> NormalizedAllergens:
    """Map user allergen strings to canonical tokens + any unverifiable names."""
    canonical: set[str] = set()
    unverifiable: set[str] = set()
    if not allergens:
        return NormalizedAllergens(frozenset(), frozenset())

    for raw in allergens:
        if not raw or not str(raw).strip():
            continue
        token = _slug_token(str(raw))
        if not token:
            continue
        if token in ALLERGEN_SYNONYMS:
            canonical.update(ALLERGEN_SYNONYMS[token])
        elif token in CANONICAL_ALLERGENS:
            canonical.add(token)
        else:
            # Never silently ignore an unknown allergen!
            unverifiable.add(token)

    return NormalizedAllergens(frozenset(canonical), frozenset(unverifiable))


def check_diet(diet: str, dish_veg_type: str, jain_friendly: bool, dish_name: str = "") -> None:
    norm_diet = normalize_diet(diet)
    veg_type = (dish_veg_type or "").strip().lower()
    allowed = DIET_ALLOW_LIST[norm_diet]

    label = f"'{dish_name}'" if dish_name else "This dish"
    if veg_type not in allowed:
        raise DomainError(
            code="DIET_VIOLATION",
            message=f"{label} is {veg_type}, which is not allowed for a {norm_diet} profile.",
            rule=f"diet:{norm_diet}",
            next_step=f"Pick a dish matching your {norm_diet} diet.",
            status_code=400,
            details={"diet": norm_diet, "dish_veg_type": veg_type},
        )
    if norm_diet == "jain" and not jain_friendly:
        raise DomainError(
            code="DIET_VIOLATION",
            message=f"{label} is not marked jain-friendly.",
            rule="diet:jain",
            next_step="Pick a jain-friendly vegetarian dish.",
            status_code=400,
            details={"diet": "jain", "jain_friendly": False},
        )


def check_allergens(
    user_allergens: Iterable[str] | None,
    dish_allergens: Iterable[str] | None,
    dish_name: str = "",
) -> None:
    norm_user = normalize_allergens(user_allergens)
    label = f"'{dish_name}'" if dish_name else "This dish"

    # If the user listed an allergen the dataset cannot verify, we flag & refuse instead of assuming safe.
    if norm_user.unverifiable:
        unknown_list = sorted(norm_user.unverifiable)
        raise DomainError(
            code="UNVERIFIABLE_ALLERGEN",
            message=(
                f"Cannot verify safety of {label} for allergen(s): {', '.join(unknown_list)}. "
                "The menu dataset only tracks dairy, gluten, soy, peanut, tree_nut, egg, and shellfish."
            ),
            rule=f"allergen_unverifiable:{','.join(unknown_list)}",
            next_step="Confirm ingredients directly with the restaurant or remove the untracked allergen from your profile before ordering.",
            status_code=400,
            details={"unverifiable_allergens": unknown_list},
        )

    dish_set = set()
    for a in (dish_allergens or []):
        slug = _slug_token(str(a))
        if slug in ALLERGEN_SYNONYMS:
            dish_set.update(ALLERGEN_SYNONYMS[slug])
        elif slug:
            dish_set.add(slug)

    conflicts = sorted(norm_user.canonical & dish_set)
    if conflicts:
        raise DomainError(
            code="ALLERGEN_CONFLICT",
            message=f"{label} contains allergen(s) you avoid: {', '.join(conflicts)}.",
            rule=f"allergen:{','.join(conflicts)}",
            next_step="Choose an alternative dish free of those allergens.",
            status_code=400,
            details={"conflicts": conflicts},
        )


def dish_safety_summary(
    diet: str,
    user_allergens: Iterable[str] | None,
    dish_veg_type: str,
    jain_friendly: bool,
    dish_allergens: Iterable[str] | None,
) -> tuple[bool, list[str]]:
    """Return (is_safe, list_of_rule_reasons) for non-raising menu annotations."""
    reasons: list[str] = []
    try:
        check_diet(diet, dish_veg_type, jain_friendly)
    except DomainError as exc:
        reasons.append(exc.rule)
    try:
        check_allergens(user_allergens, dish_allergens)
    except DomainError as exc:
        reasons.append(exc.rule)
    return (len(reasons) == 0, reasons)


def check_restaurant_open(is_open: bool, restaurant_name: str = "") -> None:
    if not is_open:
        label = restaurant_name or "This restaurant"
        raise DomainError(
            code="RESTAURANT_CLOSED",
            message=f"{label} is currently closed and not accepting orders.",
            rule="restaurant_open",
            next_step="Pick an open restaurant instead.",
            status_code=400,
        )


def check_single_restaurant(existing_restaurant_id: str | None, new_restaurant_id: str) -> None:
    if existing_restaurant_id and existing_restaurant_id != new_restaurant_id:
        raise DomainError(
            code="MULTIPLE_RESTAURANTS",
            message="Your cart already contains items from another restaurant.",
            rule="single_restaurant_cart",
            next_step="Clear your current cart or keep adding from the same restaurant.",
            status_code=409,
            details={
                "existing_restaurant_id": existing_restaurant_id,
                "attempted_restaurant_id": new_restaurant_id,
            },
        )


def check_quantity(quantity: int) -> None:
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise DomainError(
            code="INVALID_QUANTITY",
            message="Quantity must be a whole number.",
            rule="quantity_bounds",
            next_step=f"Provide a quantity between {MIN_QUANTITY} and {MAX_QUANTITY}.",
            status_code=422,
        )
    if quantity < MIN_QUANTITY or quantity > MAX_QUANTITY:
        raise DomainError(
            code="INVALID_QUANTITY",
            message=f"Quantity {quantity} is out of range ({MIN_QUANTITY}–{MAX_QUANTITY}).",
            rule="quantity_bounds",
            next_step=f"Provide a quantity between {MIN_QUANTITY} and {MAX_QUANTITY}.",
            status_code=422,
        )


def requires_high_value_ack(total: int) -> bool:
    return int(total) > HIGH_VALUE_THRESHOLD


def check_budget_warning(total: int, budget: int | None) -> bool:
    if budget is None or budget <= 0:
        return False
    return int(total) > int(budget)
