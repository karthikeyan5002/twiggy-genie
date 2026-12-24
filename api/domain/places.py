from __future__ import annotations

import re
import threading
import time
from typing import Any

import httpx

from api.db import Database, get_db
from api.domain.errors import DomainError
from api.domain.eta import CITY_CENTRES, calculate_eta_minutes, haversine_km, resolve_user_location

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OSM_USER_AGENT = "TwiggyGenie/0.1 (https://github.com/karthikeyan5002/twiggy-genie)"

GEOCODE_TTL_SECONDS = 3600.0
NEARBY_TTL_SECONDS = 900.0
NOMINATIM_MIN_INTERVAL = 1.1
OVERPASS_MIN_INTERVAL = 1.5

_cache_lock = threading.Lock()
_geocode_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_nearby_cache: dict[tuple[float, float, int], tuple[float, list[dict[str, Any]]]] = {}
_last_nominatim_call = 0.0
_last_overpass_call = 0.0


def reset_places_cache() -> None:
    """Clear OSM caches and rate timers (used in tests)."""
    global _last_nominatim_call, _last_overpass_call
    with _cache_lock:
        _geocode_cache.clear()
        _nearby_cache.clear()
        _last_nominatim_call = 0.0
        _last_overpass_call = 0.0


def _sanitize_text(raw: Any, max_len: int = 120) -> str | None:
    if raw is None:
        return None
    text = str(raw)
    # Strip control characters and collapse whitespace (OSM text is untrusted data)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None
    return text[:max_len]


def _wait_rate_slot(kind: str) -> None:
    global _last_nominatim_call, _last_overpass_call
    with _cache_lock:
        now = time.monotonic()
        if kind == "nominatim":
            wait = NOMINATIM_MIN_INTERVAL - (now - _last_nominatim_call)
            if wait > 0:
                time.sleep(wait)
            _last_nominatim_call = time.monotonic()
        else:
            wait = OVERPASS_MIN_INTERVAL - (now - _last_overpass_call)
            if wait > 0:
                time.sleep(wait)
            _last_overpass_call = time.monotonic()


def geocode_area(
    query: str,
    *,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Resolve a typed area or city name to coordinates using free OSM Nominatim.

    Falls back to CITY_CENTRES for exact known city matches if Nominatim is unreachable.
    """
    cleaned = _sanitize_text(query, max_len=140)
    if not cleaned or len(cleaned) < 2:
        raise DomainError(
            code="INVALID_LOCATION_QUERY",
            message="Enter an area or city name (at least 2 characters).",
            rule="location_validation",
            next_step="Type a neighborhood or city name, such as 'Indiranagar, Bengaluru'.",
            status_code=422,
        )

    cache_key = cleaned.lower()
    now = time.monotonic()
    with _cache_lock:
        cached = _geocode_cache.get(cache_key)
        if cached and (now - cached[0]) < GEOCODE_TTL_SECONDS:
            return {**cached[1], "cached": True}

    client = http_client or httpx.Client(timeout=8.0, headers={"User-Agent": OSM_USER_AGENT})
    owns_client = http_client is None
    try:
        _wait_rate_slot("nominatim")
        resp = client.get(
            NOMINATIM_URL,
            params={"format": "jsonv2", "q": cleaned, "limit": 1, "addressdetails": 1},
        )
        resp.raise_for_status()
        hits = resp.json()
        if not hits:
            raise DomainError(
                code="LOCATION_NOT_FOUND",
                message=f"No location matched '{cleaned}'.",
                rule="location_geocode",
                next_step="Try adding the city name, e.g. 'Koramangala, Bengaluru'.",
                status_code=404,
            )
        top = hits[0]
        addr = top.get("address") or {}
        city = _sanitize_text(
            addr.get("city") or addr.get("town") or addr.get("state_district") or addr.get("state") or cleaned,
            max_len=80,
        )
        result = {
            "query": cleaned,
            "display_name": _sanitize_text(top.get("display_name"), max_len=180) or cleaned,
            "city": city or cleaned,
            "lat": round(float(top["lat"]), 6),
            "lng": round(float(top["lon"]), 6),
            "source": "openstreetmap_nominatim",
            "cached": False,
        }
        with _cache_lock:
            _geocode_cache[cache_key] = (time.monotonic(), result)
        return result
    except DomainError:
        raise
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        # Honest fallback for known default cities if OSM Nominatim is unreachable/rate-limited
        for city_name, (c_lat, c_lng) in CITY_CENTRES.items():
            if city_name.lower() in cache_key:
                fallback = {
                    "query": cleaned,
                    "display_name": f"{city_name} city centre (fallback)",
                    "city": city_name,
                    "lat": c_lat,
                    "lng": c_lng,
                    "source": "city_centre_fallback",
                    "cached": False,
                }
                return fallback
        raise DomainError(
            code="GEOCODING_UNAVAILABLE",
            message="OpenStreetMap geocoding is temporarily unavailable or rate-limited.",
            rule="external_service_fallback",
            next_step="Retry shortly or pick one of the supported default cities (Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune).",
            status_code=503,
        )
    finally:
        if owns_client:
            client.close()


def _fetch_osm_nearby(
    lat: float,
    lng: float,
    radius_m: int,
    *,
    http_client: httpx.Client | None = None,
) -> tuple[list[dict[str, Any]], str, bool, str | None]:
    """Fetch real nearby food places from Overpass API with caching & graceful fallback."""
    cache_key = (round(float(lat), 3), round(float(lng), 3), int(radius_m))
    now = time.monotonic()
    with _cache_lock:
        cached = _nearby_cache.get(cache_key)
        if cached and (now - cached[0]) < NEARBY_TTL_SECONDS:
            return cached[1], "ok", True, None

    query = (
        f"[out:json][timeout:10];"
        f"("
        f'node["amenity"~"^(restaurant|cafe|fast_food)$"](around:{radius_m},{lat},{lng});'
        f'way["amenity"~"^(restaurant|cafe|fast_food)$"](around:{radius_m},{lat},{lng});'
        f");"
        f"out center tags 40;"
    )

    client = http_client or httpx.Client(timeout=12.0, headers={"User-Agent": OSM_USER_AGENT})
    owns_client = http_client is None
    try:
        _wait_rate_slot("overpass")
        resp = client.post(OVERPASS_URL, data={"data": query})
        resp.raise_for_status()
        payload = resp.json()
        elements = payload.get("elements") or []
        places: list[dict[str, Any]] = []
        seen_names: set[str] = set()

        for el in elements:
            tags = el.get("tags") or {}
            name = _sanitize_text(tags.get("name"), max_len=120)
            if not name:
                continue
            dedup = name.lower()
            if dedup in seen_names:
                continue
            seen_names.add(dedup)

            el_lat = el.get("lat") if el.get("lat") is not None else (el.get("center") or {}).get("lat")
            el_lng = el.get("lon") if el.get("lon") is not None else (el.get("center") or {}).get("lon")
            if el_lat is None or el_lng is None:
                continue

            cuisine_raw = _sanitize_text(tags.get("cuisine"), max_len=80)
            cuisine = cuisine_raw.replace(";", ", ").replace("_", " ").title() if cuisine_raw else None
            open_hours = _sanitize_text(tags.get("opening_hours"), max_len=100)
            street = _sanitize_text(tags.get("addr:street"), max_len=100)
            suburb = _sanitize_text(tags.get("addr:suburb") or tags.get("addr:city"), max_len=80)
            addr = ", ".join(p for p in [street, suburb] if p) or None
            amenity = _sanitize_text(tags.get("amenity"), max_len=30) or "restaurant"

            dist = round(haversine_km(lat, lng, float(el_lat), float(el_lng)), 2)
            places.append(
                {
                    "id": f"osm_{el.get('type', 'n')}_{el.get('id')}",
                    "restaurant_id": None,
                    "name": name,
                    "source": "openstreetmap",
                    "orderable": False,
                    "label": "Discover only",
                    "has_menu": False,
                    "amenity": amenity,
                    "cuisine": cuisine,
                    "address": addr,
                    "lat": float(el_lat),
                    "lng": float(el_lng),
                    "distance_km": dist,
                    # Never invent ratings, open flags, or ETAs for OpenStreetMap data!
                    "rating": None,
                    "is_open": None,
                    "open_hours": open_hours,
                    "estimated_eta_minutes": None,
                    "price_band": None,
                }
            )

        places.sort(key=lambda p: p["distance_km"])
        with _cache_lock:
            _nearby_cache[cache_key] = (time.monotonic(), places)
        return places, "ok", False, None
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        warning = (
            "Live OpenStreetMap lookup is temporarily unavailable or rate-limited; "
            "showing demo orderable places only."
        )
        _ = exc
        return [], "unavailable", False, warning
    finally:
        if owns_client:
            client.close()


def _load_demo_places(
    user: dict[str, Any],
    lat: float,
    lng: float,
    *,
    db: Database,
    city: str | None = None,
    cuisine: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    clauses = ["1=1"]
    params: list[Any] = []
    target_city = (city or user.get("city") or "").strip()
    if target_city:
        clauses.append("LOWER(city) = LOWER(?)")
        params.append(target_city)
    if cuisine and cuisine.strip():
        clauses.append("LOWER(cuisine) LIKE LOWER(?)")
        params.append(f"%{cuisine.strip()}%")

    with db.transaction() as tx:
        # NEVER fetch description!
        rows = tx.fetchall(
            f"""
            SELECT id, name, city, cuisine, lat, lng, rating, open_hours, is_open, price_band
            FROM restaurants
            WHERE {' AND '.join(clauses)}
            """,
            tuple(params),
        )

    out: list[dict[str, Any]] = []
    for r in rows:
        eta_base, dist_km = calculate_eta_minutes(15, float(r["lat"]), float(r["lng"]), lat, lng)
        out.append(
            {
                "id": r["id"],
                "restaurant_id": r["id"],
                "name": r["name"],
                "source": "demo_catalog",
                "orderable": True,
                "label": "Demo (orderable)",
                "has_menu": True,
                "amenity": "restaurant",
                "cuisine": r["cuisine"],
                "address": f"{r['city']} (demo catalog)",
                "lat": float(r["lat"]),
                "lng": float(r["lng"]),
                "distance_km": dist_km,
                "rating": float(r["rating"]),
                "is_open": bool(r["is_open"]),
                "open_hours": r["open_hours"],
                "estimated_eta_minutes": eta_base,
                "price_band": int(r["price_band"]),
            }
        )
    out.sort(key=lambda p: p["distance_km"])
    return out[: max(1, min(int(limit), 120))]


def find_nearby_places(
    user: dict[str, Any],
    *,
    db: Database | None = None,
    lat: float | None = None,
    lng: float | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    radius_m: int = 3000,
    include_osm: bool = True,
    include_demo: bool = True,
    limit: int = 24,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Return real OpenStreetMap nearby places (discover only) plus demo orderable places sorted by distance."""
    target_db = db or get_db()
    resolved_lat, resolved_lng = resolve_user_location(
        city or user.get("city") or "Bengaluru",
        lat if lat is not None else user.get("lat"),
        lng if lng is not None else user.get("lng"),
    )
    clamped_radius = max(500, min(int(radius_m or 3000), 8000))
    cap = max(1, min(int(limit or 24), 60))

    osm_places: list[dict[str, Any]] = []
    osm_status = "skipped"
    osm_cached = False
    warning: str | None = None

    if include_osm:
        osm_places, osm_status, osm_cached, warning = _fetch_osm_nearby(
            resolved_lat, resolved_lng, clamped_radius, http_client=http_client
        )
        if cuisine and cuisine.strip():
            c_low = cuisine.strip().lower()
            osm_places = [p for p in osm_places if p.get("cuisine") and c_low in p["cuisine"].lower()]

    demo_places: list[dict[str, Any]] = []
    if include_demo:
        demo_places = _load_demo_places(
            user,
            resolved_lat,
            resolved_lng,
            db=target_db,
            city=city,
            cuisine=cuisine,
            limit=cap,
        )

    combined = osm_places + demo_places
    combined.sort(key=lambda p: p["distance_km"])
    combined = combined[:cap]

    return {
        "center": {"lat": resolved_lat, "lng": resolved_lng, "city": city or user.get("city")},
        "radius_m": clamped_radius,
        "osm_status": osm_status,
        "osm_cached": osm_cached,
        "warning": warning,
        "count": len(combined),
        "orderable_count": sum(1 for p in combined if p["orderable"]),
        "discover_only_count": sum(1 for p in combined if not p["orderable"]),
        "places": combined,
    }
