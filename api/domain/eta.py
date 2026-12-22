from __future__ import annotations

import math

# Single source of truth for ETA calculation constants.
AVERAGE_SPEED_KMH: float = 30.0
EARTH_RADIUS_KM: float = 6371.0

# Default city centre coordinates used when a profile specifies only a city.
CITY_CENTRES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}


def resolve_user_location(city: str, lat: float | None = None, lng: float | None = None) -> tuple[float, float]:
    """Return user's (lat, lng), falling back to the city's default centre."""
    if lat is not None and lng is not None:
        return float(lat), float(lng)
    normalized = (city or "").strip().lower()
    for name, coords in CITY_CENTRES.items():
        if name.lower() == normalized:
            return coords
    # Safe fallback to Bengaluru centre if an unexpected city string is passed
    return CITY_CENTRES["Bengaluru"]


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_KM * c


def travel_minutes(distance_km: float, speed_kmh: float = AVERAGE_SPEED_KMH) -> int:
    if distance_km <= 0:
        return 0
    return int(math.ceil((distance_km / speed_kmh) * 60.0))


def calculate_eta_minutes(
    prep_minutes: int,
    rest_lat: float,
    rest_lng: float,
    user_lat: float,
    user_lng: float,
    speed_kmh: float = AVERAGE_SPEED_KMH,
) -> tuple[int, float]:
    """Compute (eta_minutes, distance_km) as prep time + travel time at 30 km/h."""
    dist = haversine_km(rest_lat, rest_lng, user_lat, user_lng)
    eta = int(prep_minutes) + travel_minutes(dist, speed_kmh=speed_kmh)
    return eta, round(dist, 2)
