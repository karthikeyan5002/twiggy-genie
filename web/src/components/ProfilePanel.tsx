"use client";

import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { Diet, UserProfile } from "@/lib/types";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS: { value: Diet; label: string; note: string }[] = [
  { value: "veg", label: "Vegetarian", note: "Veg dishes only" },
  { value: "jain", label: "Jain", note: "Jain-friendly veg only" },
  { value: "eggetarian", label: "Eggetarian", note: "Veg and egg dishes" },
  { value: "nonveg", label: "Non-veg", note: "All dish types" },
];
const CANONICAL_ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];

interface ProfilePanelProps {
  token: string;
  user: UserProfile;
  onSaved: (next: UserProfile) => void;
}

export function ProfilePanel({ token, user, onSaved }: ProfilePanelProps) {
  const [displayName, setDisplayName] = useState(user.display_name);
  const [city, setCity] = useState(user.city);
  const [address, setAddress] = useState(user.address);
  const [diet, setDiet] = useState<Diet>(user.diet);
  const [allergens, setAllergens] = useState<string[]>(user.allergens);
  const [customAllergen, setCustomAllergen] = useState("");
  const [budget, setBudget] = useState(user.budget != null ? String(user.budget) : "");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  function toggleAllergen(a: string) {
    setAllergens((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));
  }

  function addCustomAllergen() {
    const cleaned = customAllergen.trim().toLowerCase();
    if (!cleaned) return;
    if (!allergens.includes(cleaned)) {
      setAllergens((prev) => [...prev, cleaned]);
    }
    setCustomAllergen("");
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMessage(null);
    setError(null);
    try {
      const trimmedBudget = budget.trim();
      const parsedBudget = trimmedBudget ? Number(trimmedBudget) : null;
      if (parsedBudget !== null && (Number.isNaN(parsedBudget) || parsedBudget < 0)) {
        setError("Budget must be 0 or a positive rupee number.");
        setBusy(false);
        return;
      }

      const updated = await api.updateProfile(token, {
        display_name: displayName.trim() || user.display_name,
        city,
        address: address.trim(),
        diet,
        allergens,
        budget: parsedBudget,
        clear_budget: parsedBudget === null,
      });
      onSaved(updated);
      setMessage("Profile saved. Server rules will use these settings on your next check.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save profile.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="max-w-2xl space-y-5">
      <div>
        <h2 className="text-lg font-semibold text-ink tracking-tight">Profile &amp; guardrails</h2>
        <p className="text-xs text-muted mt-0.5">
          The server enforces these settings on every search, add-to-cart, preview, and order placement.
          Updating your profile after a preview automatically re-checks your cart before placing.
        </p>
      </div>

      <form onSubmit={handleSave} className="bg-surface border border-hairline rounded-lg p-6 space-y-5">
        <div className="grid sm:grid-cols-2 gap-4">
          <div>
            <label className="block text-xs font-medium text-secondary mb-1.5">Display name</label>
            <input
              type="text"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              className="w-full h-10 px-3 rounded border border-hairline bg-paper text-sm focus:outline-none focus:border-accent"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-secondary mb-1.5">City</label>
            <select
              value={city}
              onChange={(e) => setCity(e.target.value)}
              className="w-full h-10 px-3 rounded border border-hairline bg-paper text-sm focus:outline-none focus:border-accent"
            >
              {CITIES.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid sm:grid-cols-3 gap-4">
          <div className="sm:col-span-2">
            <label className="block text-xs font-medium text-secondary mb-1.5">
              Delivery address (never editable by the model)
            </label>
            <input
              type="text"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              className="w-full h-10 px-3 rounded border border-hairline bg-paper text-sm focus:outline-none focus:border-accent"
            />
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
              placeholder="No limit"
              className="w-full h-10 px-3 rounded border border-hairline bg-paper text-sm tabular-nums focus:outline-none focus:border-accent"
            />
          </div>
        </div>

        <div>
          <label className="block text-xs font-medium text-secondary mb-2">Diet</label>
          <div className="grid sm:grid-cols-2 gap-2">
            {DIETS.map((d) => (
              <button
                key={d.value}
                type="button"
                onClick={() => setDiet(d.value)}
                className={`p-3 rounded border text-left transition-colors ${
                  diet === d.value
                    ? "border-accent bg-accent-soft"
                    : "border-hairline bg-paper hover:border-muted"
                }`}
              >
                <div className={`text-sm font-medium ${diet === d.value ? "text-accent" : "text-ink"}`}>
                  {d.label}
                </div>
                <div className="text-[11px] text-muted mt-0.5">{d.note}</div>
              </button>
            ))}
          </div>
        </div>

        <div className="space-y-2.5">
          <label className="block text-xs font-medium text-secondary">Allergens to avoid</label>
          <div className="flex flex-wrap gap-1.5">
            {Array.from(new Set([...CANONICAL_ALLERGENS, ...allergens])).map((a) => {
              const active = allergens.includes(a);
              const isCustom = !CANONICAL_ALLERGENS.includes(a);
              return (
                <button
                  key={a}
                  type="button"
                  onClick={() => toggleAllergen(a)}
                  className={`px-2.5 py-1 rounded border text-xs transition-colors ${
                    active
                      ? isCustom
                        ? "border-danger/40 bg-dangerSoft text-danger font-medium"
                        : "border-accent bg-accent-soft text-accent font-medium"
                      : "border-hairline bg-paper text-secondary hover:border-muted"
                  }`}
                >
                  {a.replace("_", " ")}
                  {isCustom ? " (untracked)" : ""}
                </button>
              );
            })}
          </div>
          <div className="flex gap-2 pt-1">
            <input
              type="text"
              value={customAllergen}
              onChange={(e) => setCustomAllergen(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  addCustomAllergen();
                }
              }}
              placeholder="Add another allergen (e.g. sesame)"
              className="flex-1 h-9 px-3 rounded border border-hairline bg-paper text-xs focus:outline-none focus:border-accent"
            />
            <button
              type="button"
              onClick={addCustomAllergen}
              className="h-9 px-3 rounded border border-hairline bg-paper text-xs font-medium text-secondary hover:text-ink"
            >
              Add
            </button>
          </div>
          <p className="text-[11px] text-muted leading-relaxed">
            Synonyms like milk, nuts, or prawn map to canonical flags. Untracked names like sesame
            cannot be verified by the dataset, so the server blocks and flags orders rather than
            assuming they are safe.
          </p>
        </div>

        {error && (
          <div className="p-3 rounded border border-danger/30 bg-dangerSoft text-danger text-xs">
            {error}
          </div>
        )}
        {message && (
          <div className="p-3 rounded border border-safe/30 text-safe text-xs">{message}</div>
        )}

        <div className="flex items-center justify-between pt-2 border-t border-hairline">
          <span className="text-[11px] text-muted font-mono">{user.id}</span>
          <button
            type="submit"
            disabled={busy}
            className="h-9 px-5 rounded bg-accent hover:bg-accent-hover disabled:opacity-60 text-white text-sm font-medium transition-colors"
          >
            {busy ? "Saving..." : "Save changes"}
          </button>
        </div>
      </form>
    </div>
  );
}
