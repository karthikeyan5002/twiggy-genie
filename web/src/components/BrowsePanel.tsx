"use client";

import { useEffect, useState } from "react";
import { Plus, Search } from "lucide-react";
import { api, ApiError, formatRupees } from "@/lib/api";
import type { DishSearchResult, UserProfile } from "@/lib/types";

interface BrowsePanelProps {
  token: string;
  user: UserProfile;
  busyCart: boolean;
  onAddDish: (dishId: string) => Promise<void>;
}

export function BrowsePanel({ token, user, busyCart, onAddDish }: BrowsePanelProps) {
  const [query, setQuery] = useState("");
  const [maxPrice, setMaxPrice] = useState("");
  const [maxEta, setMaxEta] = useState("");
  const [results, setResults] = useState<DishSearchResult[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function runSearch(e?: React.FormEvent) {
    e?.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const data = await api.search(token, {
        q: query.trim() || undefined,
        max_price: maxPrice.trim() ? Number(maxPrice) : undefined,
        max_eta: maxEta.trim() ? Number(maxEta) : undefined,
        open_only: true,
        limit: 24,
      });
      setResults(data.results);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load dishes.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void runSearch();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user.city, user.diet, user.allergens.join(",")]);

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-lg font-semibold text-ink tracking-tight">
          Safe dishes in {user.city}
        </h2>
        <p className="text-xs text-muted mt-0.5">
          Filtered on the server for your {user.diet} profile
          {user.allergens.length > 0 ? ` without ${user.allergens.join(", ")}` : ""}. Restaurant
          descriptions are never shown or sent to any model.
        </p>
      </div>

      <form onSubmit={runSearch} className="flex flex-wrap gap-2">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="w-3.5 h-3.5 text-muted absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search dish or cuisine (dosa, biryani, paneer...)"
            className="w-full h-9 pl-8 pr-3 rounded border border-hairline bg-surface text-sm focus:outline-none focus:border-accent"
          />
        </div>
        <input
          type="number"
          min={0}
          value={maxPrice}
          onChange={(e) => setMaxPrice(e.target.value)}
          placeholder="Max ₹"
          className="w-24 h-9 px-3 rounded border border-hairline bg-surface text-sm tabular-nums focus:outline-none focus:border-accent"
        />
        <input
          type="number"
          min={0}
          value={maxEta}
          onChange={(e) => setMaxEta(e.target.value)}
          placeholder="Max min"
          className="w-24 h-9 px-3 rounded border border-hairline bg-surface text-sm tabular-nums focus:outline-none focus:border-accent"
        />
        <button
          type="submit"
          disabled={loading}
          className="h-9 px-4 rounded bg-ink text-white text-xs font-medium hover:bg-ink/90 disabled:opacity-50"
        >
          {loading ? "Searching..." : "Filter"}
        </button>
      </form>

      {error && (
        <div className="p-3 rounded border border-danger/30 bg-dangerSoft text-danger text-xs">
          {error}
        </div>
      )}

      {!loading && results.length === 0 ? (
        <div className="bg-surface border border-hairline rounded-lg p-8 text-sm text-muted">
          No open dishes matched those filters for your profile. Try increasing the price limit or
          clearing the keyword.
        </div>
      ) : (
        <div className="grid sm:grid-cols-2 gap-3">
          {results.map((dish) => (
            <div
              key={dish.dish_id}
              className="bg-surface border border-hairline rounded-lg p-4 flex flex-col justify-between gap-3"
            >
              <div className="space-y-1">
                <div className="flex items-start justify-between gap-2">
                  <h3 className="text-sm font-semibold text-ink leading-snug">{dish.dish_name}</h3>
                  <span className="text-sm font-semibold text-ink tabular-nums shrink-0">
                    {formatRupees(dish.price)}
                  </span>
                </div>
                <p className="text-xs text-secondary">
                  {dish.restaurant_name} · {dish.cuisine}
                </p>
                <div className="text-[11px] text-muted flex flex-wrap gap-x-2.5 gap-y-0.5 tabular-nums pt-0.5">
                  <span>{dish.eta_minutes} min</span>
                  <span>spice {dish.spice_level}/5</span>
                  <span>{dish.veg_type}</span>
                  {dish.jain_friendly && <span>jain</span>}
                  <span>★ {dish.rating.toFixed(1)}</span>
                </div>
              </div>

              <div className="flex items-center justify-between pt-2 border-t border-hairline">
                <span className="text-[11px] font-mono text-muted">
                  {dish.allergens.length > 0 ? dish.allergens.join(", ") : "no listed allergens"}
                </span>
                <button
                  type="button"
                  disabled={busyCart}
                  onClick={() => void onAddDish(dish.dish_id)}
                  className="inline-flex items-center gap-1 h-7 px-2.5 rounded border border-hairline bg-paper text-xs font-medium text-ink hover:border-accent hover:text-accent disabled:opacity-50 transition-colors"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Add
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
