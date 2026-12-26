"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { createClient } from "@/lib/supabase/client";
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
  const router = useRouter();
  const [mode, setMode] = useState<"signin" | "signup">("signin");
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

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const parsedBudget = budget.trim() ? Number(budget) : null;
      if (parsedBudget !== null && (!Number.isFinite(parsedBudget) || parsedBudget < 0)) {
        throw new Error("Enter a valid rupee amount for budget, or leave it blank.");
      }

      const supabase = createClient();
      if (mode === "signin") {
        const { data, error: authError } = await supabase.auth.signInWithPassword({
          email: email.trim(),
          password,
        });
        if (authError) throw authError;
        if (!data.session) throw new Error("Sign in did not return an active session.");
        const profile = await api.getProfile(data.session.access_token);
        onAuthenticated(data.session.access_token, profile);
        router.replace("/app");
      } else {
        const { data, error: authError } = await supabase.auth.signUp({
          email: email.trim(),
          password,
          options: {
            emailRedirectTo: `${window.location.origin}/auth/callback?next=/app`,
            data: {
              display_name: displayName.trim() || "Guest",
              city,
              address: address.trim(),
              diet,
              allergens: selectedAllergens,
              budget: parsedBudget,
            },
          },
        });
        if (authError) throw authError;
        if (!data.session) {
          setMode("signin");
          setError("Check your email to confirm your account, then sign in.");
          return;
        }
        const profile = await api.getProfile(data.session.access_token);
        onAuthenticated(data.session.access_token, profile);
        router.replace("/app");
      }
    } catch (caught) {
      setError(
        caught instanceof ApiError || caught instanceof Error
          ? caught.message
          : "Could not reach Supabase or the backend server."
      );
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
            Sign in to order with server-verified diet, allergen, price, and confirmation rules.
          </p>
        </div>
        <div className="md:col-span-6">
          <div className="bg-surface border border-hairline rounded-lg p-6">
            <div className="flex border-b border-hairline -mx-6 px-6 mb-5 gap-6">
              {([ ["signin", "Sign in"], ["signup", "Create account"] ] as const).map(
                ([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => { setMode(key); setError(null); }}
                    className={`pb-3 text-sm font-medium transition-colors border-b-2 -mb-px ${
                      mode === key ? "border-accent text-ink" : "border-transparent text-muted hover:text-ink"
                    }`}
                  >
                    {label}
                  </button>
                )
              )}
            </div>
            <form onSubmit={handleSubmit} className="space-y-4">
              {mode === "signup" && (
                <>
                  <label className="block text-xs font-medium text-secondary">
                    Name
                    <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} className="mt-1.5 w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink" />
                  </label>
                  <div className="grid grid-cols-2 gap-3">
                    <label className="block text-xs font-medium text-secondary">
                      City
                      <select value={city} onChange={(event) => setCity(event.target.value)} className="mt-1.5 w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink">
                        {CITIES.map((item) => <option key={item}>{item}</option>)}
                      </select>
                    </label>
                    <label className="block text-xs font-medium text-secondary">
                      Budget (₹)
                      <input type="number" min="0" value={budget} onChange={(event) => setBudget(event.target.value)} className="mt-1.5 w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink" />
                    </label>
                  </div>
                  <label className="block text-xs font-medium text-secondary">
                    Delivery address
                    <input value={address} onChange={(event) => setAddress(event.target.value)} className="mt-1.5 w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink" />
                  </label>
                  <label className="block text-xs font-medium text-secondary">
                    Diet
                    <select value={diet} onChange={(event) => setDiet(event.target.value as Diet)} className="mt-1.5 w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink">
                      {DIETS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
                    </select>
                  </label>
                  <fieldset>
                    <legend className="text-xs font-medium text-secondary mb-1.5">Allergens to avoid</legend>
                    <div className="flex flex-wrap gap-1.5">
                      {ALLERGENS.map((item) => {
                        const active = selectedAllergens.includes(item);
                        return <button key={item} type="button" onClick={() => setSelectedAllergens((current) => active ? current.filter((value) => value !== item) : [...current, item])} className={`px-2.5 py-1 rounded border text-xs ${active ? "border-accent bg-accent-soft text-accent font-medium" : "border-hairline bg-paper text-secondary"}`}>{item.replace("_", " ")}</button>;
                      })}
                    </div>
                  </fieldset>
                </>
              )}
              <label className="block text-xs font-medium text-secondary">
                Email
                <input type="email" required value={email} onChange={(event) => setEmail(event.target.value)} autoComplete="email" className="mt-1.5 w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink" />
              </label>
              <label className="block text-xs font-medium text-secondary">
                Password
                <input type="password" required minLength={6} value={password} onChange={(event) => setPassword(event.target.value)} autoComplete={mode === "signup" ? "new-password" : "current-password"} className="mt-1.5 w-full h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink" />
              </label>
              {error && <div role="alert" className="p-3 rounded border border-danger/30 bg-dangerSoft text-danger text-xs leading-relaxed">{error}</div>}
              <button type="submit" disabled={busy} className="w-full h-10 rounded bg-accent hover:bg-accent-hover disabled:opacity-60 text-white text-sm font-medium">
                {busy ? "Working…" : mode === "signin" ? "Sign in" : "Create account"}
              </button>
            </form>
          </div>
        </div>
      </main>
    </div>
  );
}
