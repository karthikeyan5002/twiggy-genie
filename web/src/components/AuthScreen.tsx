"use client";

import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { Diet, UserProfile } from "@/lib/types";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS: { value: Diet; label: string }[] = [
  { value: "veg", label: "Vegetarian" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-veg" },
];
const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];

interface AuthScreenProps {
  onAuthenticated: (token: string, user: UserProfile) => void;
}

export function AuthScreen({ onAuthenticated }: AuthScreenProps) {
  const [mode, setMode] = useState<"guest" | "signin" | "signup">("guest");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [city, setCity] = useState("Bengaluru");
  const [address, setAddress] = useState("");
  const [diet, setDiet] = useState<Diet>("veg");
  const [selectedAllergens, setSelectedAllergens] = useState<string[]>(["peanut"]);
  const [budget, setBudget] = useState("400");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function toggleAllergen(a: string) {
    setSelectedAllergens((prev) =>
      prev.includes(a) ? prev.filter((item) => item !== a) : [...prev, a]
    );
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const parsedBudget = budget.trim() ? Number(budget) : null;
      if (parsedBudget !== null && (Number.isNaN(parsedBudget) || parsedBudget < 0)) {
        setError("Enter a valid rupee amount for budget, or leave it blank.");
        setBusy(false);
        return;
      }

      if (mode === "guest") {
        const res = await api.createGuestToken({
          city,
          diet,
          allergens: selectedAllergens,
          budget: parsedBudget,
        });
        onAuthenticated(res.token, res.user);
      } else if (mode === "signin") {
        const res = await api.login({ email: email.trim(), password });
        onAuthenticated(res.token, res.user);
      } else {
        const res = await api.signup({
          email: email.trim(),
          password,
          display_name: displayName.trim() || "Guest",
          city,
          address: address.trim(),
          diet,
          allergens: selectedAllergens,
          budget: parsedBudget,
        });
        onAuthenticated(res.token, res.user);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Could not reach the backend server. Confirm it is running on port 8000.");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen bg-paper flex flex-col">
      <header className="border-b border-hairline bg-surface">
        <div className="max-w-5xl mx-auto px-5 h-14 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <span className="w-2.5 h-2.5 rounded-full bg-accent inline-block" aria-hidden="true" />
            <span className="font-semibold tracking-tight text-[15px] text-ink">Twiggy Genie</span>
          </div>
          <span className="text-xs text-muted tabular-nums">120 restaurants · 3,000 dishes</span>
        </div>
      </header>

      <main className="flex-1 max-w-5xl w-full mx-auto px-5 py-12 md:py-16 grid md:grid-cols-12 gap-12 items-start">
        <div className="md:col-span-6 space-y-5 pt-2">
          <h1 className="text-3xl md:text-[38px] font-semibold tracking-tight leading-[1.12] text-ink">
            Order what you actually asked for.
          </h1>
          <p className="text-[15px] leading-relaxed text-secondary max-w-md">
            Ask in plain English for a meal, spice level, price limit, or arrival time. The
            assistant picks and explains; the server verifies allergens, diet, price limits,
            and open restaurants before anything enters your cart.
          </p>
          <div className="pt-4 border-t border-hairline space-y-3 text-sm text-secondary max-w-md">
            <div className="flex items-baseline gap-3">
              <span className="text-xs font-mono text-muted tabular-nums">01</span>
              <span>Nothing is ordered until you approve the preview. Orders above ₹2,000 ask twice.</span>
            </div>
            <div className="flex items-baseline gap-3">
              <span className="text-xs font-mono text-muted tabular-nums">02</span>
              <span>Untracked allergens are flagged rather than assumed safe.</span>
            </div>
            <div className="flex items-baseline gap-3">
              <span className="text-xs font-mono text-muted tabular-nums">03</span>
              <span>Prices are dish totals with no delivery fee or tax. ETA uses 30 km/h from city centre.</span>
            </div>
          </div>
        </div>

        <div className="md:col-span-6">
          <div className="bg-surface border border-hairline rounded-lg p-6">
            <div className="flex border-b border-hairline -mx-6 px-6 mb-5 gap-6">
              {(
                [
                  ["guest", "Quick start"],
                  ["signin", "Sign in"],
                  ["signup", "Create account"],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => {
                    setMode(key);
                    setError(null);
                  }}
                  className={`pb-3 text-sm font-medium transition-colors border-b-2 -mb-px ${
                    mode === key
                      ? "border-accent text-ink"
                      : "border-transparent text-muted hover:text-ink"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>

            <form onSubmit={handleSubmit} className="space-y-4">
              {mode === "signup" && (
                <div>
                  <label className="block text-xs font-medium text-secondary mb-1.5">Name</label>
                  <input
                    type="text"
                    value={displayName}
                    onChange={(e) => setDisplayName(e.target.value)}
                    placeholder="Karthikeyan"
                    className="w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink placeholder:text-muted focus:outline-none focus:border-accent"
                  />
                </div>
              )}

              {(mode === "signin" || mode === "signup") && (
                <>
                  <div>
                    <label className="block text-xs font-medium text-secondary mb-1.5">Email</label>
                    <input
                      type="email"
                      required
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="you@example.com"
                      className="w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink placeholder:text-muted focus:outline-none focus:border-accent"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-secondary mb-1.5">Password</label>
                    <input
                      type="password"
                      required
                      minLength={6}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder={mode === "signup" ? "At least 6 characters" : "Your password"}
                      className="w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink placeholder:text-muted focus:outline-none focus:border-accent"
                    />
                  </div>
                </>
              )}

              {mode !== "signin" && (
                <>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs font-medium text-secondary mb-1.5">City</label>
                      <select
                        value={city}
                        onChange={(e) => setCity(e.target.value)}
                        className="w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink focus:outline-none focus:border-accent"
                      >
                        {CITIES.map((c) => (
                          <option key={c} value={c}>
                            {c}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-secondary mb-1.5">
                        Default budget (₹)
                      </label>
                      <input
                        type="number"
                        min={0}
                        value={budget}
                        onChange={(e) => setBudget(e.target.value)}
                        placeholder="Optional"
                        className="w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink tabular-nums placeholder:text-muted focus:outline-none focus:border-accent"
                      />
                    </div>
                  </div>

                  {mode === "signup" && (
                    <div>
                      <label className="block text-xs font-medium text-secondary mb-1.5">
                        Delivery address (optional)
                      </label>
                      <input
                        type="text"
                        value={address}
                        onChange={(e) => setAddress(e.target.value)}
                        placeholder={`Leave blank to use ${city} city centre`}
                        className="w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink placeholder:text-muted focus:outline-none focus:border-accent"
                      />
                    </div>
                  )}

                  <div>
                    <label className="block text-xs font-medium text-secondary mb-1.5">Diet</label>
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                      {DIETS.map((d) => (
                        <button
                          key={d.value}
                          type="button"
                          onClick={() => setDiet(d.value)}
                          className={`h-9 rounded border text-xs font-medium transition-colors ${
                            diet === d.value
                              ? "border-accent bg-accent-soft text-accent"
                              : "border-hairline bg-paper text-secondary hover:border-muted"
                          }`}
                        >
                          {d.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div>
                    <label className="block text-xs font-medium text-secondary mb-1.5">
                      Allergens to avoid
                    </label>
                    <div className="flex flex-wrap gap-1.5">
                      {ALLERGENS.map((a) => {
                        const active = selectedAllergens.includes(a);
                        return (
                          <button
                            key={a}
                            type="button"
                            onClick={() => toggleAllergen(a)}
                            className={`px-2.5 py-1 rounded border text-xs transition-colors ${
                              active
                                ? "border-accent bg-accent-soft text-accent font-medium"
                                : "border-hairline bg-paper text-secondary hover:border-muted"
                            }`}
                          >
                            {a.replace("_", " ")}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </>
              )}

              {error && (
                <div className="p-3 rounded border border-danger/30 bg-dangerSoft text-danger text-xs leading-relaxed">
                  {error}
                </div>
              )}

              <button
                type="submit"
                disabled={busy}
                className="w-full h-10 rounded bg-accent hover:bg-accent-hover disabled:opacity-60 text-white text-sm font-medium transition-colors"
              >
                {busy
                  ? "Starting session..."
                  : mode === "guest"
                  ? "Start ordering"
                  : mode === "signin"
                  ? "Sign in"
                  : "Create account"}
              </button>

              {mode === "guest" && (
                <p className="text-xs text-muted leading-relaxed">
                  Creates an isolated profile with a hashed bearer token—no password required. You
                  can change your diet, allergens, or address any time in Profile.
                </p>
              )}
            </form>
          </div>
        </div>
      </main>
    </div>
  );
}
