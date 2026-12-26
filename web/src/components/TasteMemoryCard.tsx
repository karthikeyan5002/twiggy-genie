"use client";

import { useMemo, useState } from "react";
import { ArrowUpRight, Heart, Leaf, Sparkles, UtensilsCrossed } from "lucide-react";
import type { ChatMessage, Order } from "@/lib/types";

interface TasteMemoryCardProps {
  orders: Order[];
  messages: ChatMessage[];
}

function getConversationCue(messages: ChatMessage[]) {
  const recent = messages
    .filter((message) => message.role === "user")
    .slice(-8)
    .map((message) => message.content.toLowerCase())
    .join(" ");

  if (!recent) return "Your next chat will add a fresh note";
  if (/spicy|chilli|chili|heat/.test(recent)) return "A little heat sounds good";
  if (/light|quick|fast|healthy/.test(recent)) return "Keeping the next plate easy";
  if (/sweet|dessert|cake|ice cream/.test(recent)) return "Leaving room for something sweet";
  if (/jain|vegetarian|vegan|veg\b/.test(recent)) return "Plant-forward picks are on your mind";
  if (/under\s*₹?\s*\d|budget|price|afford/.test(recent)) return "Keeping an eye on the spend";
  return "Still exploring what sounds good";
}

export function TasteMemoryCard({ orders, messages }: TasteMemoryCardProps) {
  const [loved, setLoved] = useState(false);
  const [tilt, setTilt] = useState({ x: 0, y: 0 });

  const favoriteDish = useMemo(() => {
    const counts = new Map<string, number>();
    for (const order of orders) {
      for (const item of order.items) {
        counts.set(item.name, (counts.get(item.name) ?? 0) + item.quantity);
      }
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1])[0] ?? null;
  }, [orders]);
  const conversationCue = useMemo(() => getConversationCue(messages), [messages]);

  function handlePointerMove(event: React.PointerEvent<HTMLElement>) {
    if (event.pointerType !== "mouse" || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      return;
    }
    const bounds = event.currentTarget.getBoundingClientRect();
    const x = (event.clientX - bounds.left) / bounds.width - 0.5;
    const y = (event.clientY - bounds.top) / bounds.height - 0.5;
    setTilt({ x: Number((-y * 3.5).toFixed(2)), y: Number((x * 4.5).toFixed(2)) });
  }

  return (
    <section className="taste-card-perspective" aria-label="Your food notes">
      <div
        className="taste-card"
        onPointerMove={handlePointerMove}
        onPointerLeave={() => setTilt({ x: 0, y: 0 })}
        style={{ transform: `perspective(900px) rotateX(${tilt.x}deg) rotateY(${tilt.y}deg)` }}
      >
        <div className="taste-card__halo" aria-hidden="true" />
        <div className="taste-card__float taste-card__float--one" aria-hidden="true">
          <Sparkles size={17} />
        </div>
        <div className="taste-card__float taste-card__float--two" aria-hidden="true">
          <Leaf size={20} />
        </div>
        <div className="relative z-10 flex items-start justify-between gap-4">
          <div>
            <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-accent">Your table, lately</p>
            <h3 className="mt-1 font-editorial text-xl leading-tight text-ink">Food notes</h3>
          </div>
          <span className="taste-card__icon" aria-hidden="true">
            <UtensilsCrossed size={19} />
          </span>
        </div>

        <div className="relative z-10 mt-4 flex items-center gap-3 rounded-xl border border-hairline/80 bg-surface/65 px-3 py-2.5">
          <span className="taste-card__dish-mark" aria-hidden="true"><UtensilsCrossed size={15} /></span>
          <div className="min-w-0">
            <span className="text-[9px] font-semibold uppercase tracking-[0.15em] text-muted">Most ordered</span>
            <p className="truncate text-sm font-semibold text-ink">
              {favoriteDish ? favoriteDish[0] : "A favorite is still ahead"}
            </p>
          </div>
          {favoriteDish && <span className="ml-auto shrink-0 text-[10px] text-secondary">×{favoriteDish[1]}</span>}
        </div>

        <div className="relative z-10 mt-3 flex items-center gap-2 text-[11px] text-secondary">
          <Sparkles size={14} className="shrink-0 text-accent" aria-hidden="true" />
          <span className="truncate">{conversationCue}</span>
        </div>

        <div className="relative z-10 mt-5 flex items-center justify-between border-t border-hairline/70 pt-4">
          <span className="inline-flex items-center gap-1.5 text-[10px] text-secondary">
            <ArrowUpRight size={13} aria-hidden="true" />
            Personal to your account
          </span>
          <button
            type="button"
            aria-label={loved ? "Remove heart reaction from your taste card" : "Heart your taste card"}
            aria-pressed={loved}
            onClick={() => setLoved((current) => !current)}
            className={`taste-card__reaction ${loved ? "taste-card__reaction--active" : ""}`}
          >
            <Heart size={17} fill={loved ? "currentColor" : "none"} aria-hidden="true" />
          </button>
        </div>
      </div>
    </section>
  );
}
