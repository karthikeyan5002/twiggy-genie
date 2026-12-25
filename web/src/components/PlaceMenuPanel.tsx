"use client";

import { useEffect, useState } from "react";
import { ArrowLeft, Plus } from "lucide-react";
import { api, ApiError, formatRupees } from "@/lib/api";
import type { RestaurantMenuResponse } from "@/lib/types";

interface PlaceMenuPanelProps {
  token: string;
  restaurantId: string;
  busyCart: boolean;
  onBack: () => void;
  onAddDish: (dishId: string) => Promise<void>;
}

export function PlaceMenuPanel({
  token,
  restaurantId,
  busyCart,
  onBack,
  onAddDish,
}: PlaceMenuPanelProps) {
  const [safeOnly, setSafeOnly] = useState(false);
  const [data, setData] = useState<RestaurantMenuResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    api
      .getMenu(token, restaurantId, safeOnly)
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err) => {
        if (active) setError(err instanceof ApiError ? err.message : "Could not load menu.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [token, restaurantId, safeOnly]);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-secondary hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
        >
          <ArrowLeft className="w-3.5 h-3.5" aria-hidden="true" />
          Back
        </button>

        <label className="inline-flex items-center gap-2 text-xs text-secondary cursor-pointer">
          <input
            type="checkbox"
            checked={safeOnly}
            onChange={(e) => setSafeOnly(e.target.checked)}
            className="rounded border-hairline text-accent focus:ring-accent"
          />
          Show only safe dishes for my profile
        </label>
      </div>

      {loading ? (
        <div className="bg-surface border border-hairline rounded-lg p-6 text-sm text-muted">
          Loading menu...
        </div>
      ) : error ? (
        <div role="alert" className="bg-dangerSoft border border-danger/30 rounded-lg p-4 text-xs text-danger">
          {error}
        </div>
      ) : !data ? (
        <div className="bg-surface border border-hairline rounded-lg p-6 text-sm text-muted">
          Restaurant menu could not be found.
        </div>
      ) : (
        <>
          <header className="bg-surface border border-hairline rounded-lg p-5 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-lg font-semibold text-ink tracking-tight">
                {data.restaurant.name}
              </h1>
              <span className="text-[11px] px-1.5 py-0.5 rounded border border-accent-border bg-accent-soft text-accent font-medium">
                Demo (orderable)
              </span>
              {!data.restaurant.is_open && (
                <span className="text-[11px] px-1.5 py-0.5 rounded border border-danger/30 bg-dangerSoft text-danger font-medium">
                  Closed
                </span>
              )}
            </div>
            <p className="text-xs text-muted tabular-nums">
              {data.restaurant.cuisine} · {data.restaurant.city} · ★{" "}
              {data.restaurant.rating.toFixed(1)} · hours {data.restaurant.open_hours}
            </p>
            <p className="text-[11px] text-muted">
              Restaurant descriptions are excluded so untrusted text can never reach the assistant or prompt.
            </p>
          </header>

          {data.dishes.length === 0 ? (
            <div className="bg-surface border border-hairline rounded-lg p-6 text-sm text-muted">
              No dishes on this menu match your current safety filter.
            </div>
          ) : (
            <ul className="divide-y divide-hairline bg-surface border border-hairline rounded-lg">
              {data.dishes.map((dish) => (
                <li
                  key={dish.dish_id}
                  className="p-4 flex items-center justify-between gap-4"
                >
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium text-ink">{dish.name}</span>
                      {!dish.safe_for_user && (
                        <span className="text-[11px] text-danger">
                          Blocked ({dish.unsafe_reasons.join(", ")})
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] text-muted flex flex-wrap gap-x-2.5 tabular-nums">
                      <span>{dish.veg_type}</span>
                      {dish.jain_friendly && <span>jain</span>}
                      <span>spice {dish.spice_level}/5</span>
                      <span>~{dish.eta_minutes} min</span>
                      <span>
                        {dish.allergens.length > 0
                          ? `allergens: ${dish.allergens.join(", ")}`
                          : "no listed allergens"}
                      </span>
                    </div>
                  </div>

                  <div className="flex items-center gap-3 shrink-0">
                    <span className="text-sm font-semibold text-ink tabular-nums">
                      {formatRupees(dish.price)}
                    </span>
                    <button
                      type="button"
                      disabled={busyCart || !data.restaurant.is_open || !dish.safe_for_user}
                      onClick={() => void onAddDish(dish.dish_id)}
                      className="inline-flex items-center gap-1 h-8 px-3 rounded border border-hairline bg-paper text-xs font-medium text-ink hover:border-accent hover:text-accent disabled:opacity-40 disabled:cursor-not-allowed focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent transition-colors"
                    >
                      <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                      Add
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
