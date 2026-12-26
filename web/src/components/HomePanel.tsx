"use client";

import { useCallback, useEffect, useState } from "react";
import { Compass, MapPin, Plus } from "lucide-react";
import { api, ApiError, formatRupees } from "@/lib/api";
import type {
  NearbyPlace,
  NearbyPlacesResponse,
  RecommendationsResponse,
  UserProfile,
} from "@/lib/types";

type PlaceFilter = "all" | "orderable" | "discover";

interface HomePanelProps {
  token: string;
  user: UserProfile;
  busyCart: boolean;
  onUserUpdated: (next: UserProfile) => void;
  onOpenMenu: (restaurantId: string) => void;
  onAddDish: (dishId: string) => Promise<void>;
}

export function HomePanel({
  token,
  user,
  busyCart,
  onUserUpdated,
  onOpenMenu,
  onAddDish,
}: HomePanelProps) {
  const [areaInput, setAreaInput] = useState("");
  const [locating, setLocating] = useState(false);
  const [locationNote, setLocationNote] = useState<string | null>(null);
  const [locationError, setLocationError] = useState<string | null>(null);

  const [filter, setFilter] = useState<PlaceFilter>("all");
  const [placesData, setPlacesData] = useState<NearbyPlacesResponse | null>(null);
  const [placesLoading, setPlacesLoading] = useState(true);
  const [placesError, setPlacesError] = useState<string | null>(null);

  const [recsData, setRecsData] = useState<RecommendationsResponse | null>(null);
  const [recsLoading, setRecsLoading] = useState(true);
  const [recsError, setRecsError] = useState<string | null>(null);

  const loadPlaces = useCallback(
    async (activeUser: UserProfile, activeFilter: PlaceFilter) => {
      setPlacesLoading(true);
      setPlacesError(null);
      try {
        const res = await api.nearbyPlaces(token, {
          lat: activeUser.lat,
          lng: activeUser.lng,
          city: activeUser.city,
          radius_m: 3000,
          include_osm: activeFilter !== "orderable",
          include_demo: activeFilter !== "discover",
          limit: 24,
        });
        setPlacesData(res);
      } catch (err) {
        setPlacesError(err instanceof ApiError ? err.message : "Could not load nearby places.");
      } finally {
        setPlacesLoading(false);
      }
    },
    [token]
  );

  const loadRecommendations = useCallback(async () => {
    setRecsLoading(true);
    setRecsError(null);
    try {
      const res = await api.recommendations(token, { limit: 6 });
      setRecsData(res);
    } catch (err) {
      setRecsError(err instanceof ApiError ? err.message : "Could not load recommendations.");
    } finally {
      setRecsLoading(false);
    }
  }, [token]);

  useEffect(() => {
    void loadPlaces(user, filter);
  }, [user.lat, user.lng, user.city, filter, loadPlaces, user]);

  useEffect(() => {
    void loadRecommendations();
  }, [user.city, user.diet, user.budget, user.lat, user.lng, loadRecommendations]);

  async function useBrowserLocation() {
    setLocationError(null);
    setLocationNote(null);
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      setLocationError("Geolocation is unavailable in this browser. Type your area below instead.");
      return;
    }
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        try {
          const updated = await api.updateProfile(token, {
            lat: Number(pos.coords.latitude.toFixed(6)),
            lng: Number(pos.coords.longitude.toFixed(6)),
            address: `GPS location (${pos.coords.latitude.toFixed(4)}, ${pos.coords.longitude.toFixed(4)})`,
          });
          onUserUpdated(updated);
          setLocationNote("Using your device location for nearby places and ETA.");
        } catch (err) {
          setLocationError(err instanceof ApiError ? err.message : "Could not save your location.");
        } finally {
          setLocating(false);
        }
      },
      () => {
        setLocating(false);
        setLocationError("Location permission denied. Type your area or neighborhood below instead.");
      },
      { enableHighAccuracy: false, timeout: 8000 }
    );
  }

  async function handleAreaSearch(e: React.FormEvent) {
    e.preventDefault();
    const q = areaInput.trim();
    if (q.length < 2) {
      setLocationError("Enter an area or city name (at least 2 characters).");
      return;
    }
    setLocating(true);
    setLocationError(null);
    setLocationNote(null);
    try {
      const geo = await api.geocodePlace(token, q);
      const updated = await api.updateProfile(token, {
        city: geo.city,
        address: geo.display_name,
        lat: geo.lat,
        lng: geo.lng,
      });
      onUserUpdated(updated);
      setAreaInput("");
      setLocationNote(
        geo.source === "city_centre_fallback"
          ? `Geocoding unavailable; centered on ${geo.city} city centre.`
          : `Location set to ${geo.display_name}.`
      );
    } catch (err) {
      setLocationError(err instanceof ApiError ? err.message : "Could not look up that area.");
    } finally {
      setLocating(false);
    }
  }

  return (
    <div className="space-y-6">
      {/* Location control bar */}
      <section className="bg-surface border border-hairline rounded-lg p-5 space-y-3" aria-label="Location settings">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-lg font-semibold text-ink tracking-tight">Nearby places</h1>
            <p className="text-xs text-secondary mt-0.5 flex items-center gap-1.5">
              <MapPin className="w-3.5 h-3.5 text-muted shrink-0" aria-hidden="true" />
              <span>{user.address || `${user.city} city centre`}</span>
            </p>
          </div>
          <button
            type="button"
            disabled={locating}
            onClick={useBrowserLocation}
            className="inline-flex items-center gap-1.5 h-8 px-3 rounded border border-hairline bg-paper text-xs font-medium text-ink hover:border-accent hover:text-accent disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent transition-colors"
          >
            <Compass className="w-3.5 h-3.5" aria-hidden="true" />
            {locating ? "Locating..." : "Use my location"}
          </button>
        </div>

        <form onSubmit={handleAreaSearch} className="flex flex-wrap gap-2">
          <label htmlFor="area-input" className="sr-only">
            Type an area or neighborhood
          </label>
          <input
            id="area-input"
            type="text"
            value={areaInput}
            onChange={(e) => setAreaInput(e.target.value)}
            placeholder="Or type an area (e.g. Koramangala, Bengaluru)"
            className="flex-1 min-w-[200px] h-9 px-3 rounded border border-hairline bg-paper text-sm text-ink placeholder:text-muted focus:outline-none focus:border-accent"
          />
          <button
            type="submit"
            disabled={locating}
            className="h-9 px-4 rounded bg-ink text-paper text-xs font-medium hover:bg-ink/90 disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
          >
            Set area
          </button>
        </form>

        {locationNote && <p className="text-xs text-safe">{locationNote}</p>}
        {locationError && (
          <p role="alert" className="text-xs text-danger">
            {locationError}
          </p>
        )}
      </section>

      {/* Explained recommendations */}
      <section className="space-y-3" aria-label="Recommended dishes">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-ink tracking-tight">
              Picks for {recsData ? recsData.meal_period.replace("_", " ") : "right now"}
            </h2>
            <p className="text-xs text-muted">
              Ranked by distance, hours, diet, budget, order history, and time of day.
            </p>
          </div>
          {recsData?.notice && (
            <span className="text-[11px] text-secondary">{recsData.notice}</span>
          )}
        </div>

        {recsLoading ? (
          <div className="grid sm:grid-cols-2 gap-3">
            {[0, 1].map((i) => (
              <div key={i} className="bg-surface border border-hairline rounded-lg p-4 h-28 animate-pulse" />
            ))}
          </div>
        ) : recsError ? (
          <div role="alert" className="p-4 rounded-lg border border-danger/30 bg-dangerSoft text-danger text-xs">
            {recsError}
          </div>
        ) : !recsData || recsData.recommendations.length === 0 ? (
          <div className="bg-surface border border-hairline rounded-lg p-5 text-xs text-muted">
            No safe orderable recommendations right now. Check your allergens or widen your budget in Profile.
          </div>
        ) : (
          <div className="grid sm:grid-cols-2 gap-3">
            {recsData.recommendations.map((rec) => (
              <article
                key={rec.dish_id}
                className="bg-surface border border-hairline rounded-lg p-4 flex flex-col justify-between gap-3"
              >
                <div className="space-y-1.5">
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-sm font-semibold text-ink leading-snug">{rec.dish_name}</h3>
                    <span className="text-sm font-semibold text-ink tabular-nums shrink-0">
                      {formatRupees(rec.price)}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-[11px]">
                    <span className="text-secondary">{rec.restaurant_name}</span>
                    <span
                      className={`px-1.5 py-0.5 rounded border font-medium ${
                        rec.badge === "popular"
                          ? "border-accent-border bg-accent-soft text-accent"
                          : "border-hairline bg-paper text-muted"
                      }`}
                    >
                      {rec.badge}
                    </span>
                    <span className="text-muted tabular-nums">{rec.eta_minutes} min</span>
                  </div>
                  <p className="text-xs text-secondary leading-relaxed">{rec.reason}</p>
                </div>

                <div className="flex items-center justify-between pt-2 border-t border-hairline">
                  <button
                    type="button"
                    onClick={() => onOpenMenu(rec.restaurant_id)}
                    className="text-xs text-muted hover:text-ink underline-offset-2 hover:underline"
                  >
                    View menu
                  </button>
                  <button
                    type="button"
                    disabled={busyCart}
                    onClick={() => void onAddDish(rec.dish_id)}
                    className="inline-flex items-center gap-1 h-7 px-2.5 rounded border border-hairline bg-paper text-xs font-medium text-ink hover:border-accent hover:text-accent disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent transition-colors"
                  >
                    <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                    Add
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      {/* Nearby places (OSM + Demo catalog) */}
      <section className="space-y-3" aria-label="Nearby restaurants and cafes">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-ink tracking-tight">Places around you</h2>
            <p className="text-xs text-muted">
              Real OpenStreetMap entries are marked Discover only (no invented menus or ratings).
            </p>
          </div>

          <div role="tablist" aria-label="Filter nearby places" className="inline-flex rounded border border-hairline bg-surface p-0.5 text-xs">
            {(
              [
                ["all", "All"],
                ["orderable", "Demo (orderable)"],
                ["discover", "Discover only"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={filter === key}
                onClick={() => setFilter(key)}
                className={`px-2.5 py-1 rounded font-medium transition-colors ${
                  filter === key ? "bg-paper text-ink border border-hairline" : "text-muted hover:text-ink"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        {placesData?.warning && (
          <div className="p-3 rounded border border-accent-border bg-accent-soft text-accent text-xs">
            {placesData.warning}
          </div>
        )}

        {placesLoading ? (
          <div className="space-y-2">
            {[0, 1, 2].map((i) => (
              <div key={i} className="bg-surface border border-hairline rounded-lg h-16 animate-pulse" />
            ))}
          </div>
        ) : placesError ? (
          <div role="alert" className="p-4 rounded-lg border border-danger/30 bg-dangerSoft text-danger text-xs">
            {placesError}
          </div>
        ) : !placesData || placesData.places.length === 0 ? (
          <div className="bg-surface border border-hairline rounded-lg p-6 text-sm text-muted">
            No places found for this filter. Try switching to All or updating your area above.
          </div>
        ) : (
          <ul className="divide-y divide-hairline bg-surface border border-hairline rounded-lg">
            {placesData.places.map((place: NearbyPlace) => (
              <li
                key={place.id}
                className="p-4 flex flex-wrap items-center justify-between gap-3"
              >
                <div className="min-w-0 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-ink">{place.name}</span>
                    <span
                      className={`text-[11px] px-1.5 py-0.5 rounded border font-medium ${
                        place.orderable
                          ? "border-accent-border bg-accent-soft text-accent"
                          : "border-hairline bg-paper text-muted"
                      }`}
                    >
                      {place.label}
                    </span>
                    {place.is_open === false && (
                      <span className="text-[11px] text-danger font-medium">Closed</span>
                    )}
                  </div>
                  <div className="text-xs text-muted flex flex-wrap gap-x-2.5 gap-y-0.5 tabular-nums">
                    <span>{place.distance_km.toFixed(2)} km</span>
                    {place.cuisine && <span>{place.cuisine}</span>}
                    {place.open_hours && <span>{place.open_hours}</span>}
                    {place.rating !== null ? (
                      <span>★ {place.rating.toFixed(1)}</span>
                    ) : (
                      <span>No rating data</span>
                    )}
                    {place.estimated_eta_minutes !== null && (
                      <span>~{place.estimated_eta_minutes} min</span>
                    )}
                  </div>
                </div>

                {place.orderable && place.restaurant_id ? (
                  <button
                    type="button"
                    onClick={() => onOpenMenu(place.restaurant_id as string)}
                    className="h-8 px-3 rounded border border-hairline bg-paper text-xs font-medium text-ink hover:border-accent hover:text-accent focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent transition-colors"
                  >
                    View menu
                  </button>
                ) : (
                  <span className="text-[11px] text-muted">No online menu</span>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
