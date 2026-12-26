"use client";

import { useState } from "react";
import Image from "next/image";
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
    <main className="min-h-screen bg-paper text-ink lg:grid lg:grid-cols-2">
      <section className="relative isolate flex min-h-[340px] flex-col overflow-hidden bg-ink px-6 py-7 text-paper sm:px-10 sm:py-9 lg:min-h-screen lg:px-16 lg:py-12" aria-label="About Twiggy Genie">
        <div className="relative z-10 flex items-center gap-3">
          <Image
            src="/twiggy-genie-mark.svg"
            alt="Twiggy Genie logo"
            width={52}
            height={52}
            priority
            className="h-12 w-12 rounded-full bg-[#F7F4EE] p-1"
          />
          <span className="font-semibold tracking-tight text-lg">Twiggy Genie</span>
        </div>

        <div className="relative z-10 mt-16 max-w-xl sm:mt-20 lg:mt-28">
          <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-[#D4B891]">
            Neighborhood food, well chosen
          </p>
          <h1 className="mt-5 font-editorial text-[46px] leading-[0.98] tracking-tight text-paper sm:text-6xl lg:text-[68px]">
            A good meal,
            <br />
            close to home.
          </h1>
          <p className="mt-6 max-w-md text-[15px] leading-7 text-paper/80 sm:text-base">
            Find something worth sitting down for. The food is local. The choice is yours.
          </p>
        </div>

        <Image
          src="/twiggy-genie-mark.svg"
          alt=""
          aria-hidden="true"
          width={230}
          height={230}
          className="pointer-events-none absolute -bottom-12 right-4 h-48 w-48 rotate-[-9deg] opacity-[0.12] sm:h-56 sm:w-56 lg:bottom-16 lg:right-10"
        />

        <div className="relative z-10 mt-auto hidden max-w-xl border-t border-paper/20 pt-6 sm:block lg:pt-8">
          <div className="grid grid-cols-3 gap-4 text-[10px] font-semibold uppercase tracking-[0.09em] text-paper/85 sm:text-[11px]">
            <span>Your diet, respected</span>
            <span>Prices up front</span>
            <span>You confirm the order</span>
          </div>
        </div>
      </section>

      <section className="flex min-h-[560px] items-center justify-center px-5 py-12 sm:px-10 lg:min-h-screen lg:px-16" aria-label="Sign in or create an account">
        <div className="w-full max-w-[500px]">
          <div className="mb-9">
            <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-accent">
              Back at your table
            </p>
            <h2 className="mt-3 font-editorial text-[42px] leading-tight tracking-tight text-ink sm:text-5xl">
              {mode === "signin" ? "Welcome back." : "Make yourself at home."}
            </h2>
            <p className="mt-3 text-sm leading-6 text-secondary">
              {mode === "signin"
                ? "Sign in to continue with food that fits."
                : "A few details help us find food that fits your table."}
            </p>
          </div>

          <div>
            <div role="tablist" aria-label="Account options" className="mb-7 flex gap-2 border-b border-hairline pb-2">
              {([ ["signin", "Sign in"], ["signup", "Create account"] ] as const).map(
                ([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    role="tab"
                    aria-selected={mode === key}
                    onClick={() => { setMode(key); setError(null); }}
                    className={`rounded-md px-4 py-2.5 text-sm font-medium transition-colors ${
                      mode === key ? "bg-subtle text-ink" : "text-muted hover:bg-subtle/70 hover:text-ink"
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
              <button type="submit" disabled={busy} className="mt-2 flex h-12 w-full items-center justify-center rounded-md bg-accent px-4 text-paper text-sm font-semibold transition-colors hover:bg-accent-hover disabled:opacity-60">
                {busy ? "Working…" : mode === "signin" ? "Sign in" : "Create account"}
              </button>
            </form>
            <div className="mt-8 border-t border-hairline pt-5 text-xs leading-5 text-secondary">
              <p>Diet and allergen checks are part of every order.</p>
              <p className="mt-1 font-medium text-ink">Nothing is placed until you confirm.</p>
            </div>
          </div>
        </div>
      </section>
      </main>
  );
}
