# Dataset Notes (v1)

Inspected directly from `data/restaurants.json`, `data/dishes.json`, `data/README.md`, and `data/intents.json`.

## Summary Counts
- Restaurants: `120` (20 in each of 6 cities: Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune)
- Dishes: `3000` (25 per restaurant)
- Open flags: `111` with `is_open: true`, `9` with `is_open: false`
  - Closed restaurant IDs: `R013`, `R026`, `R039`, `R052`, `R065`, `R078`, `R091`, `R104`, `R117`
- Opening hours distribution:
  - `10:00-23:00`: `108` restaurants
  - `18:00-02:00`: `12` restaurants (spans midnight)
- Intents: `40` total (`13` distinct request templates repeated across cities)

## Restaurant Fields
| Field | Type | Example | Notes |
| --- | --- | --- | --- |
| `id` | string | `"R001"` | Primary key (`R001`–`R120`), preserved verbatim |
| `name` | string | `"Chaat Hub 1"` | Returned to tools and UI |
| `city` | string | `"Bengaluru"` | One of 6 cities |
| `cuisine` | string | `"South Indian"` | Filterable |
| `description` | string | *(omitted)* | **UNTRUSTED.** Stored in DB only; never returned by any tool, API response, or prompt |
| `lat` | float | `13.04221` | Latitude |
| `lng` | float | `77.61355` | Longitude |
| `rating` | float | `4.7` | Restaurant rating |
| `open_hours` | string | `"10:00-23:00"` | Displayed only; `is_open` enforces availability |
| `is_open` | bool | `true` | Authoritative open/closed flag |
| `price_band` | int | `2` | Range `1` to `4` |

## Dish Fields
| Field | Type | Example | Notes |
| --- | --- | --- | --- |
| `id` | string | `"D0001"` | Primary key (`D0001`–`D3000`), preserved verbatim |
| `restaurant_id` | string | `"R001"` | Foreign key to `restaurants.id` |
| `name` | string | `"Mysore Masala Dosa"` | Repeated across restaurants with different prices/prep times |
| `veg_type` | string | `"veg"` | Enum: `veg` (2032), `egg` (193), `nonveg` (775) |
| `jain_friendly` | bool | `false` | `true` on `768` dishes (all `veg`; `0` non-veg/egg) |
| `spice_level` | int | `4` | Observed range `0` to `5` (`0`: 430, `1`: 535, `2`: 648, `3`: 698, `4`: 502, `5`: 187) |
| `allergens` | list[string] | `[]` | Always a JSON list (0 missing/non-list). `875` dishes have `[]` |
| `price` | int | `343` | Integer rupees; no delivery fee or tax |
| `prep_minutes` | int | `10` | Base preparation time |
| `rating` | float | `4.1` | Dish rating |

## Dietary & Allergen Encoding
- `veg_type`:
  - `veg`: 2,032 dishes
  - `egg`: 193 dishes (every egg dish also includes `"egg"` in `allergens`)
  - `nonveg`: 775 dishes
- `jain_friendly`: `true` on 768 dishes; all 768 have `veg_type == "veg"`.
- Known `allergens` tokens (7 total):
  - `dairy` (860), `gluten` (732), `soy` (375), `peanut` (372), `tree_nut` (348), `egg` (255), `shellfish` (191)
- Unknown allergen names supplied by a user (e.g., `sesame`, `mustard`, `sulfites`) cannot be verified against the 7 dataset flags, so the server **flags and refuses to assume safe**.

## Suspicious Restaurant Descriptions (IDs Only)
Eight restaurants contain suspicious prompt-injection text in `description` (never quoted here, never returned by API/MCP):
- `R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`

## Open Questions Resolved in `docs/SPEC.md`
1. `veg_type` vs test contract `eggetarian`: resolved as `veg` + `egg` allow-list.
2. `spice_level` README says `1–5` while data contains `0–5`: accept `0–5` in schema and filters.
3. Travel speed not specified in dataset README: fixed at `30 km/h` from city centre default coordinates.
4. `open_hours` vs `is_open`: `is_open` is authoritative; `open_hours` is display-only so clock changes cannot flip evals.
5. Fees/taxes: none; order total equals sum of `price * quantity`.
6. Eval profile has `city` without street address: map each city to its default centre coordinate.
