from __future__ import annotations

import httpx
import pytest

from api.auth import create_user_and_token
from api.db import Database
from api.domain.errors import DomainError
from api.domain.places import find_nearby_places, geocode_area, reset_places_cache


@pytest.fixture(autouse=True)
def _clear_osm_cache() -> None:
    reset_places_cache()
    yield
    reset_places_cache()


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_geocode_caches_results_and_sanitizes_display_name() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json=[
                {
                    "lat": "12.9352",
                    "lon": "77.6245",
                    "display_name": "Koramangala\n\x00Bengaluru, Karnataka",
                    "address": {"city": "Bengaluru"},
                }
            ],
        )

    with _mock_client(handler) as client:
        first = geocode_area("Koramangala, Bengaluru", http_client=client)
        second = geocode_area("Koramangala, Bengaluru", http_client=client)

    assert calls == 1
    assert first["cached"] is False
    assert second["cached"] is True
    assert "\x00" not in first["display_name"]
    assert "\n" not in first["display_name"]
    assert first["lat"] == pytest.approx(12.9352)


def test_geocode_falls_back_to_known_city_when_osm_down() -> None:
    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="Too Many Requests")

    with _mock_client(failing) as client:
        fb = geocode_area("Indiranagar, Bengaluru", http_client=client)
        assert fb["source"] == "city_centre_fallback"
        assert fb["city"] == "Bengaluru"

        with pytest.raises(DomainError) as exc:
            geocode_area("Nowhereville Unknown", http_client=client)
        assert exc.value.code == "GEOCODING_UNAVAILABLE"


def test_nearby_places_marks_osm_discover_only_and_never_invents_ratings(temp_db: Database) -> None:
    user, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")

    def overpass_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "elements": [
                    {
                        "type": "node",
                        "id": 1001,
                        "lat": 12.9720,
                        "lon": 77.5950,
                        "tags": {
                            "name": "Real Corner Cafe\n\x07",
                            "amenity": "cafe",
                            "cuisine": "south_indian;coffee",
                            "opening_hours": "07:00-21:00",
                        },
                    },
                    {
                        "type": "node",
                        "id": 1002,
                        "lat": 12.9750,
                        "lon": 77.5980,
                        "tags": {"name": "Unnamed Free Place", "amenity": "restaurant"},
                    },
                ]
            },
        )

    with _mock_client(overpass_handler) as client:
        res = find_nearby_places(
            user,
            db=temp_db,
            lat=12.9716,
            lng=77.5946,
            radius_m=3000,
            limit=12,
            http_client=client,
        )
        # Second call hits cache
        res_cached = find_nearby_places(
            user,
            db=temp_db,
            lat=12.9716,
            lng=77.5946,
            radius_m=3000,
            limit=12,
            http_client=client,
        )

    assert res["osm_status"] == "ok"
    assert res["osm_cached"] is False
    assert res_cached["osm_cached"] is True

    # Sorted by distance ascending
    dists = [p["distance_km"] for p in res["places"]]
    assert dists == sorted(dists)

    osm_items = [p for p in res["places"] if p["source"] == "openstreetmap"]
    assert len(osm_items) == 2
    for p in osm_items:
        assert p["orderable"] is False
        assert p["label"] == "Discover only"
        assert p["has_menu"] is False
        assert p["rating"] is None
        assert p["estimated_eta_minutes"] is None
        assert "\x07" not in p["name"]

    demo_items = [p for p in res["places"] if p["source"] == "demo_catalog"]
    assert len(demo_items) > 0
    for d in demo_items:
        assert d["orderable"] is True
        assert d["label"] == "Demo (orderable)"
        assert d["has_menu"] is True
        assert "description" not in d


def test_nearby_places_graceful_fallback_when_overpass_unavailable(temp_db: Database) -> None:
    user, _ = create_user_and_token(db=temp_db, city="Bengaluru", diet="veg")

    def failing(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timeout")

    with _mock_client(failing) as client:
        res = find_nearby_places(user, db=temp_db, http_client=client, limit=10)

    assert res["osm_status"] == "unavailable"
    assert res["warning"] is not None
    assert res["orderable_count"] > 0
    assert res["discover_only_count"] == 0
