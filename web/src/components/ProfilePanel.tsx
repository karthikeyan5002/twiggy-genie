"use client";

import { useEffect, useRef, useState } from "react";
import { Camera, Check, MapPin, ShieldCheck, Utensils } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { createClient } from "@/lib/supabase/client";
import type { Diet, UserProfile } from "@/lib/types";
import type { ChatMessage, Order } from "@/lib/types";
import { TasteMemoryCard } from "@/components/TasteMemoryCard";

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
  orders: Order[];
  messages: ChatMessage[];
  onSaved: (next: UserProfile) => void;
}

const fieldClass =
  "mt-2 h-11 w-full rounded-xl border border-hairline bg-paper px-3.5 text-sm text-ink outline-none transition focus:border-accent focus:ring-2 focus:ring-accent/15";

export function ProfilePanel({ token, user, orders, messages, onSaved }: ProfilePanelProps) {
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
  const [avatarUrl, setAvatarUrl] = useState<string | null>(null);
  const [avatarBusy, setAvatarBusy] = useState(false);
  const [bannerUrl, setBannerUrl] = useState<string | null>(null);
  const [bannerPath, setBannerPath] = useState<string | null>(null);
  const [savedBannerPath, setSavedBannerPath] = useState<string | null>(null);
  const [bannerColor, setBannerColor] = useState("#67805d");
  const [savedBannerColor, setSavedBannerColor] = useState("#67805d");
  const [bannerBusy, setBannerBusy] = useState(false);
  const [identityTilt, setIdentityTilt] = useState({ x: 0, y: 0 });
  const avatarInputRef = useRef<HTMLInputElement>(null);
  const bannerInputRef = useRef<HTMLInputElement>(null);
  const initials = (displayName.trim() || user.email || "TG")
    .split(/[\s@._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0].toUpperCase())
    .join("");

  useEffect(() => {
    let active = true;
    void (async () => {
      const supabase = createClient();
      const { data, error: authError } = await supabase.auth.getUser();
      if (authError) throw authError;
      const metadata = data.user?.user_metadata ?? {};
      const avatarPath = metadata.avatar_path;
      const storedBannerPath = metadata.banner_path;
      const storedBannerColor = metadata.banner_color;
      if (typeof storedBannerColor === "string" && /^#[\da-f]{6}$/i.test(storedBannerColor)) {
        if (active) {
          setBannerColor(storedBannerColor);
          setSavedBannerColor(storedBannerColor);
        }
      }
      const storage = supabase.storage.from("twiggy-avatars");
      if (typeof avatarPath === "string" && avatarPath) {
        const { data: signed, error: signedError } = await storage.createSignedUrl(avatarPath, 60 * 60);
        if (signedError) throw signedError;
        if (active) setAvatarUrl(signed.signedUrl);
      }
      if (typeof storedBannerPath === "string" && storedBannerPath) {
        const { data: signed, error: signedError } = await storage.createSignedUrl(storedBannerPath, 60 * 60);
        if (signedError) throw signedError;
        if (active) {
          setBannerPath(storedBannerPath);
          setSavedBannerPath(storedBannerPath);
          setBannerUrl(signed.signedUrl);
        }
      }
    })().catch(() => {
      if (active) setAvatarUrl(null);
    });
    return () => {
      active = false;
    };
  }, [user.id]);

  useEffect(() => {
    if (!message) return;
    const timeout = window.setTimeout(() => setMessage(null), 1800);
    return () => window.clearTimeout(timeout);
  }, [message]);

  function handleIdentityPointerMove(event: React.PointerEvent<HTMLElement>) {
    if (event.pointerType !== "mouse" || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      return;
    }
    const bounds = event.currentTarget.getBoundingClientRect();
    const x = (event.clientX - bounds.left) / bounds.width - 0.5;
    const y = (event.clientY - bounds.top) / bounds.height - 0.5;
    setIdentityTilt({ x: Number((-y * 4).toFixed(2)), y: Number((x * 5).toFixed(2)) });
  }

  async function handleAvatarChange(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = "";
    if (!file) return;
    if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
      setError("Choose a JPG, PNG, or WebP image.");
      return;
    }
    if (file.size > 3 * 1024 * 1024) {
      setError("Profile photos must be 3 MB or smaller.");
      return;
    }

    setAvatarBusy(true);
    setError(null);
    setMessage(null);
    try {
      const supabase = createClient();
      const { data: authData, error: authError } = await supabase.auth.getUser();
      if (authError) throw authError;
      if (!authData.user) throw new Error("Sign in again before changing your photo.");

      const path = `${authData.user.id}/profile-image`;
      const { error: uploadError } = await supabase.storage.from("twiggy-avatars").upload(path, file, {
        cacheControl: "3600",
        contentType: file.type,
        upsert: true,
      });
      if (uploadError) throw uploadError;

      const { error: metadataError } = await supabase.auth.updateUser({
        data: { avatar_path: path },
      });
      if (metadataError) throw metadataError;

      const { data: signed, error: signedError } = await supabase.storage
        .from("twiggy-avatars")
        .createSignedUrl(path, 60 * 60);
      if (signedError) throw signedError;
      setAvatarUrl(signed.signedUrl);
      setMessage("Profile photo updated.");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not upload your profile photo.");
    } finally {
      setAvatarBusy(false);
    }
  }

  async function handleBannerGifChange(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = "";
    if (!file) return;
    if (file.type !== "image/gif") {
      setError("Choose a GIF for the animated banner.");
      return;
    }
    if (file.size > 3 * 1024 * 1024) {
      setError("Banner GIFs must be 3 MB or smaller.");
      return;
    }

    setBannerBusy(true);
    setError(null);
    setMessage(null);
    try {
      const supabase = createClient();
      const { data: authData, error: authError } = await supabase.auth.getUser();
      if (authError) throw authError;
      if (!authData.user) throw new Error("Sign in again before changing your banner.");
      const path = `${authData.user.id}/profile-banner`;
      const { error: uploadError } = await supabase.storage.from("twiggy-avatars").upload(path, file, {
        cacheControl: "3600",
        contentType: "image/gif",
        upsert: true,
      });
      if (uploadError) throw uploadError;
      const { error: metadataError } = await supabase.auth.updateUser({ data: { banner_path: path } });
      if (metadataError) throw metadataError;
      const { data: signed, error: signedError } = await supabase.storage
        .from("twiggy-avatars")
        .createSignedUrl(path, 60 * 60);
      if (signedError) throw signedError;
      setBannerPath(path);
      setSavedBannerPath(path);
      setBannerUrl(signed.signedUrl);
      setMessage("Animated banner updated.");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not upload your banner GIF.");
    } finally {
      setBannerBusy(false);
    }
  }

  function toggleAllergen(allergen: string) {
    setAllergens((current) =>
      current.includes(allergen)
        ? current.filter((item) => item !== allergen)
        : [...current, allergen]
    );
  }

  function addCustomAllergen() {
    const cleaned = customAllergen.trim().toLowerCase();
    if (!cleaned) return;
    if (!allergens.includes(cleaned)) setAllergens((current) => [...current, cleaned]);
    setCustomAllergen("");
  }

  async function handleSave(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage(null);
    setError(null);
    try {
      const trimmedBudget = budget.trim();
      const parsedBudget = trimmedBudget ? Number(trimmedBudget) : null;
      if (parsedBudget !== null && (!Number.isFinite(parsedBudget) || parsedBudget < 0)) {
        setError("Budget must be 0 or a positive rupee number.");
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
      if (bannerColor !== savedBannerColor || bannerPath !== savedBannerPath) {
        const { error: bannerError } = await createClient().auth.updateUser({
          data: { banner_color: bannerColor, banner_path: bannerPath },
        });
        if (bannerError) throw bannerError;
        setSavedBannerColor(bannerColor);
        setSavedBannerPath(bannerPath);
      }
      onSaved(updated);
      setMessage("Your preferences are saved and active for the next menu check.");
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Failed to save profile.");
    } finally {
      setBusy(false);
    }
  }

  const profileDirty =
    displayName.trim() !== user.display_name ||
    city !== user.city ||
    address.trim() !== user.address ||
    diet !== user.diet ||
    JSON.stringify([...allergens].sort()) !== JSON.stringify([...user.allergens].sort()) ||
    budget !== (user.budget == null ? "" : String(user.budget)) ||
    bannerColor !== savedBannerColor ||
    bannerPath !== savedBannerPath;

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6 pb-8">
      <header className="flex flex-col gap-4 border-b border-hairline pb-5 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="mb-2 text-[11px] font-semibold uppercase tracking-[0.2em] text-accent">
            Your table, your rules
          </p>
          <h2 className="font-editorial text-4xl leading-none tracking-tight text-ink sm:text-5xl">
            Your profile
          </h2>
          <p className="mt-3 max-w-2xl text-sm leading-6 text-secondary">
            Set the details Genie uses to find meals that fit your day. Diet and allergy checks are
            enforced by the server at every cart and order step.
          </p>
        </div>
        <div className="flex items-center gap-2 self-start rounded-full border border-safe/25 bg-safe/5 px-3 py-2 text-xs font-medium text-safe sm:self-auto">
          <ShieldCheck size={15} aria-hidden="true" />
          Safety checks on
        </div>
      </header>

      <div className="grid gap-5 lg:grid-cols-[minmax(240px,0.72fr)_minmax(0,1.7fr)]">
        <aside className="space-y-4">
          <section
            className="profile-identity-perspective overflow-hidden rounded-2xl border border-hairline bg-surface"
            onPointerMove={handleIdentityPointerMove}
            onPointerLeave={() => setIdentityTilt({ x: 0, y: 0 })}
            style={{ transform: `perspective(900px) rotateX(${identityTilt.x}deg) rotateY(${identityTilt.y}deg)` }}
          >
            <div className="profile-identity-card__banner relative h-28 overflow-hidden" style={{ backgroundColor: bannerColor }}>
              <div className="absolute inset-0 opacity-70" style={{ background: `linear-gradient(125deg, ${bannerColor}, color-mix(in srgb, ${bannerColor} 68%, #15221a))` }} />
              {bannerUrl && (
                // The animated image is delivered through a short-lived signed URL from the private bucket.
                // eslint-disable-next-line @next/next/no-img-element
                <img src={bannerUrl} alt="" aria-hidden="true" className="absolute inset-0 h-full w-full object-cover" />
              )}
              <div className="profile-identity-card__banner-shade absolute inset-0" aria-hidden="true" />
            </div>
            <div className="relative px-5 pb-5">
              <div className="profile-identity-card__avatar -mt-9 flex h-[4.5rem] w-[4.5rem] items-center justify-center overflow-hidden rounded-2xl border-4 border-surface bg-accent text-xl font-semibold text-paper shadow-sm">
                {avatarUrl ? (
                  // A signed private-bucket URL is scoped to this account and expires after one hour.
                  // eslint-disable-next-line @next/next/no-img-element
                  <img src={avatarUrl} alt={`${displayName || "Your"} profile`} className="h-full w-full object-cover" />
                ) : (
                  initials || "TG"
                )}
              </div>
              <h3 className="mt-3 truncate text-lg font-semibold text-ink">
                {displayName.trim() || "Your Twiggy profile"}
              </h3>
              <p className="mt-1 truncate text-xs text-muted">{user.email || "Personal account"}</p>
              <div className="mt-3">
                <input
                  ref={avatarInputRef}
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  onChange={(event) => void handleAvatarChange(event)}
                  className="sr-only"
                  aria-label="Choose profile photo"
                />
                <button
                  type="button"
                  onClick={() => avatarInputRef.current?.click()}
                  disabled={avatarBusy}
                  className="inline-flex h-9 items-center gap-2 rounded-lg border border-hairline bg-paper px-3 text-xs font-semibold text-secondary transition hover:border-accent hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent disabled:opacity-60"
                >
                  <Camera size={14} aria-hidden="true" />
                  {avatarBusy ? "Uploading photo…" : avatarUrl ? "Change photo" : "Add profile photo"}
                </button>
                <p className="mt-1.5 text-[10px] text-muted">Private · JPG, PNG, or WebP · up to 3 MB</p>
              </div>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <input
                  ref={bannerInputRef}
                  type="file"
                  accept="image/gif"
                  onChange={(event) => void handleBannerGifChange(event)}
                  className="sr-only"
                  aria-label="Choose animated banner GIF"
                />
                <button
                  type="button"
                  onClick={() => bannerInputRef.current?.click()}
                  disabled={bannerBusy}
                  className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-hairline bg-paper px-2.5 text-[11px] font-semibold text-secondary transition hover:border-accent hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent disabled:opacity-60"
                >
                  <Camera size={13} aria-hidden="true" />
                  {bannerBusy ? "Uploading…" : bannerUrl ? "Change GIF" : "Use a GIF"}
                </button>
                <label className="inline-flex h-8 items-center gap-2 rounded-lg border border-hairline bg-paper px-2.5 text-[11px] font-semibold text-secondary">
                  Banner color
                  <input
                    type="color"
                    aria-label="Banner color"
                    value={bannerColor}
                    onChange={(event) => {
                      setBannerColor(event.target.value);
                      setBannerUrl(null);
                      setBannerPath(null);
                    }}
                    className="h-5 w-6 cursor-pointer rounded border-0 bg-transparent p-0"
                  />
                </label>
              </div>
              <p className="mt-1.5 text-[10px] text-muted">Choose a tint or upload an animated GIF · up to 3 MB</p>
              <div className="mt-5 space-y-3 border-t border-hairline pt-4 text-sm">
                <div className="flex items-center gap-2.5 text-secondary">
                  <MapPin size={16} className="shrink-0 text-accent" aria-hidden="true" />
                  <span className="truncate">{city || "Choose your city"}</span>
                </div>
                <div className="flex items-center gap-2.5 text-secondary">
                  <Utensils size={16} className="shrink-0 text-accent" aria-hidden="true" />
                  <span>{DIETS.find((item) => item.value === diet)?.label} menu</span>
                </div>
              </div>
            </div>
          </section>

          <TasteMemoryCard orders={orders} messages={messages} />

          <section className="rounded-2xl border border-hairline bg-subtle/70 p-5">
            <div className="flex items-center gap-2 text-sm font-semibold text-ink">
              <ShieldCheck size={16} className="text-safe" aria-hidden="true" />
              How your guardrails work
            </div>
            <p className="mt-2 text-xs leading-5 text-secondary">
              Your preferences are checked when dishes are added, before checkout, and again when an
              order is placed. Changing this profile can make an existing cart need a fresh check.
            </p>
          </section>
        </aside>

        <form onSubmit={handleSave} className="space-y-4">
          <section className="rounded-2xl border border-hairline bg-surface p-5 sm:p-6">
            <div className="mb-5 flex items-start justify-between gap-4">
              <div>
                <p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-muted">01 / Delivery</p>
                <h3 className="mt-1 font-editorial text-2xl text-ink">Where to find you</h3>
              </div>
              <MapPin size={19} className="mt-1 text-accent" aria-hidden="true" />
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="text-xs font-medium text-secondary">
                Display name
                <input type="text" value={displayName} onChange={(event) => setDisplayName(event.target.value)} className={fieldClass} />
              </label>
              <label className="text-xs font-medium text-secondary">
                City
                <select value={city} onChange={(event) => setCity(event.target.value)} className={fieldClass}>
                  {CITIES.map((item) => <option key={item} value={item}>{item}</option>)}
                </select>
              </label>
              <label className="text-xs font-medium text-secondary sm:col-span-2">
                Delivery address
                <input type="text" value={address} onChange={(event) => setAddress(event.target.value)} className={fieldClass} />
                <span className="mt-1.5 block text-[11px] font-normal text-muted">
                  Genie can’t change this. Orders use the address saved here.
                </span>
              </label>
            </div>
          </section>

          <section className="rounded-2xl border border-hairline bg-surface p-5 sm:p-6">
            <div className="mb-5 flex items-start justify-between gap-4">
              <div>
                <p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-muted">02 / Preferences</p>
                <h3 className="mt-1 font-editorial text-2xl text-ink">What feels right</h3>
              </div>
              <Utensils size={19} className="mt-1 text-accent" aria-hidden="true" />
            </div>
            <fieldset>
              <legend className="text-xs font-medium text-secondary">Dietary preference</legend>
              <div className="mt-2 grid gap-2 sm:grid-cols-2">
                {DIETS.map((item) => {
                  const selected = diet === item.value;
                  return (
                    <button
                      key={item.value}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => setDiet(item.value)}
                      className={`flex min-h-[66px] items-center justify-between rounded-xl border px-3.5 py-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${selected ? "border-accent bg-accent-soft" : "border-hairline bg-paper hover:border-muted"}`}
                    >
                      <span>
                        <span className={`block text-sm font-semibold ${selected ? "text-accent" : "text-ink"}`}>{item.label}</span>
                        <span className="mt-0.5 block text-[11px] text-muted">{item.note}</span>
                      </span>
                      {selected && <Check size={16} className="text-accent" aria-hidden="true" />}
                    </button>
                  );
                })}
              </div>
            </fieldset>
            <div className="mt-5">
              <label htmlFor="profile-budget" className="text-xs font-medium text-secondary">Usual meal budget</label>
              <div className="relative mt-2 max-w-xs">
                <span className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-sm text-muted">₹</span>
                <input id="profile-budget" type="number" min={0} value={budget} onChange={(event) => setBudget(event.target.value)} placeholder="No limit" className={`${fieldClass} mt-0 pl-8 tabular-nums`} />
              </div>
              <p className="mt-1.5 text-[11px] text-muted">Leave blank if you don’t want a default budget.</p>
            </div>
          </section>

          <section className="rounded-2xl border border-hairline bg-surface p-5 sm:p-6">
            <div className="mb-4">
              <p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-muted">03 / Ingredients</p>
              <h3 className="mt-1 font-editorial text-2xl text-ink">Keep these off your plate</h3>
            </div>
            <fieldset>
              <legend className="text-xs text-secondary">Select any ingredients you avoid</legend>
              <div className="mt-3 flex flex-wrap gap-2">
                {Array.from(new Set([...CANONICAL_ALLERGENS, ...allergens])).map((allergen) => {
                  const selected = allergens.includes(allergen);
                  const untracked = !CANONICAL_ALLERGENS.includes(allergen);
                  return (
                    <button
                      key={allergen}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => toggleAllergen(allergen)}
                      className={`rounded-full border px-3 py-2 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${selected ? (untracked ? "border-danger/40 bg-dangerSoft text-danger" : "border-accent bg-accent-soft text-accent") : "border-hairline bg-paper text-secondary hover:border-muted"}`}
                    >
                      {allergen.replaceAll("_", " ")}{untracked ? " · untracked" : ""}
                    </button>
                  );
                })}
              </div>
            </fieldset>
            <div className="mt-4 flex flex-col gap-2 sm:flex-row">
              <input
                aria-label="Add another allergen"
                type="text"
                value={customAllergen}
                onChange={(event) => setCustomAllergen(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    addCustomAllergen();
                  }
                }}
                placeholder="Add another, like sesame"
                className={`${fieldClass} mt-0 h-10 sm:max-w-sm`}
              />
              <button type="button" onClick={addCustomAllergen} className="h-10 rounded-xl border border-hairline bg-paper px-4 text-xs font-semibold text-secondary transition hover:border-accent hover:text-ink">Add ingredient</button>
            </div>
            <p className="mt-3 text-[11px] leading-5 text-muted">
              Milk, nuts, and prawn map to tracked flags. Other ingredients, such as sesame, can’t be
              verified against this menu and will be treated cautiously.
            </p>
          </section>

          {(error || message) && (
            <div role={error ? "alert" : "status"} className={`rounded-xl border p-3.5 text-xs leading-5 ${error ? "border-danger/30 bg-dangerSoft text-danger" : "border-safe/30 bg-safe/5 text-safe"}`}>
              {message || error}
            </div>
          )}

          {profileDirty && (
            <div className="sticky bottom-3 flex flex-col gap-3 rounded-2xl border border-hairline bg-surface/95 p-3 shadow-lg backdrop-blur sm:flex-row sm:items-center sm:justify-between sm:px-4">
              <span className="text-xs text-secondary">Unsaved profile changes</span>
              <button type="submit" disabled={busy} className="inline-flex h-11 items-center justify-center gap-2 rounded-xl bg-accent px-6 text-sm font-semibold text-paper transition hover:bg-accent-hover disabled:cursor-wait disabled:opacity-60">
                {busy ? "Saving preferences…" : "Save profile"}
                {!busy && <Check size={15} aria-hidden="true" />}
              </button>
            </div>
          )}
        </form>
      </div>
    </div>
  );
}
