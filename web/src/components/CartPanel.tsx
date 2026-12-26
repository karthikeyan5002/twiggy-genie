"use client";

import { Minus, Plus, Trash2 } from "lucide-react";
import { formatRupees } from "@/lib/api";
import type { Cart, UserProfile } from "@/lib/types";

interface CartPanelProps {
  cart: Cart;
  user: UserProfile;
  busy: boolean;
  hasActivePreview: boolean;
  onUpdateQty: (dishId: string, nextQty: number) => void;
  onRemove: (dishId: string) => void;
  onClear: () => void;
  onPreview: () => void;
}

export function CartPanel({
  cart,
  user,
  busy,
  hasActivePreview,
  onUpdateQty,
  onRemove,
  onClear,
  onPreview,
}: CartPanelProps) {
  const isEmpty = !cart.items || cart.items.length === 0;

  return (
    <aside className="bg-surface border border-hairline rounded-lg flex flex-col max-h-[calc(100vh-5.5rem)]">
      <div className="px-4 py-3 border-b border-hairline flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold text-ink">Cart</h2>
          <p className="text-xs text-muted">
            {isEmpty
              ? "Nothing added yet"
              : `${cart.restaurant_name ?? "Restaurant"} · ${cart.eta_minutes} min`}
          </p>
        </div>
        {!isEmpty && (
          <button
            type="button"
            disabled={busy}
            onClick={onClear}
            className="text-xs text-muted hover:text-danger transition-colors"
          >
            Clear
          </button>
        )}
      </div>

      <div className="flex-1 overflow-y-auto px-4 py-3">
        {isEmpty ? (
          <div className="py-8 text-xs text-muted leading-relaxed">
            Your cart is empty. Ask Genie for something to eat, or add a dish directly from the
            Browse tab.
          </div>
        ) : (
          <div className="space-y-3">
            {cart.restaurant_is_open === false && (
              <div className="p-2.5 rounded border border-danger/30 bg-dangerSoft text-danger text-xs">
                This restaurant is currently closed and cannot accept orders.
              </div>
            )}

            <ul className="divide-y divide-hairline">
              {cart.items.map((item) => (
                <li key={item.dish_id} className="py-3 first:pt-0 last:pb-0 space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-sm font-medium text-ink leading-snug">{item.name}</div>
                      <div className="text-[11px] text-muted mt-0.5 flex flex-wrap gap-x-2">
                        <span>{item.veg_type}</span>
                        {item.jain_friendly && <span>jain</span>}
                        <span>spice {item.spice_level}/5</span>
                      </div>
                    </div>
                    <span className="text-sm font-medium text-ink tabular-nums shrink-0">
                      {formatRupees(item.line_total)}
                    </span>
                  </div>

                  {!item.safe_for_user && (
                    <div className="text-[11px] text-danger">
                      Flagged: {item.unsafe_reasons.join(", ")}
                    </div>
                  )}

                  <div className="flex items-center justify-between">
                    <div className="inline-flex items-center border border-hairline rounded bg-paper">
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={`Decrease quantity of ${item.name}`}
                        onClick={() =>
                          item.quantity <= 1
                            ? onRemove(item.dish_id)
                            : onUpdateQty(item.dish_id, item.quantity - 1)
                        }
                        className="w-7 h-7 flex items-center justify-center text-secondary hover:text-ink disabled:opacity-40"
                      >
                        {item.quantity <= 1 ? (
                          <Trash2 className="w-3.5 h-3.5" />
                        ) : (
                          <Minus className="w-3.5 h-3.5" />
                        )}
                      </button>
                      <span className="w-7 text-center text-xs font-medium tabular-nums">
                        {item.quantity}
                      </span>
                      <button
                        type="button"
                        disabled={busy}
                        aria-label={`Increase quantity of ${item.name}`}
                        onClick={() => onUpdateQty(item.dish_id, item.quantity + 1)}
                        className="w-7 h-7 flex items-center justify-center text-secondary hover:text-ink disabled:opacity-40"
                      >
                        <Plus className="w-3.5 h-3.5" />
                      </button>
                    </div>
                    <span className="text-[11px] text-muted tabular-nums">
                      {formatRupees(item.unit_price)} each
                    </span>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      <div className="px-4 py-3 border-t border-hairline bg-subtle/60 space-y-2.5 rounded-b-lg">
        <div className="space-y-1 text-xs">
          <div className="flex justify-between text-secondary">
            <span>Diet &amp; allergens</span>
            <span className="text-safe font-medium">
              {user.diet}
              {user.allergens.length > 0 ? ` · no ${user.allergens.join(", ")}` : ""}
            </span>
          </div>
          <div className="flex justify-between text-secondary">
            <span>Delivery fee &amp; tax</span>
            <span className="tabular-nums">₹0</span>
          </div>
          <div className="flex justify-between text-sm font-semibold text-ink pt-1 border-t border-hairline">
            <span>Total</span>
            <span className="tabular-nums">{formatRupees(cart.total)}</span>
          </div>
        </div>

        {cart.requires_high_value_ack && !isEmpty && (
          <p className="text-[11px] text-accent leading-snug">
            Over ₹2,000. You will be asked to confirm twice before placing this order.
          </p>
        )}
        {cart.over_budget && !isEmpty && (
          <p className="text-[11px] text-accent leading-snug">
            Above your saved budget of {formatRupees(user.budget ?? 0)}.
          </p>
        )}

        <button
          type="button"
          disabled={isEmpty || busy}
          onClick={onPreview}
          className="w-full h-9 rounded border border-ink bg-ink text-paper hover:bg-ink/90 disabled:bg-subtle disabled:border-hairline disabled:text-muted text-xs font-medium transition-colors"
        >
          {hasActivePreview ? "Refresh order preview" : "Preview order"}
        </button>
      </div>
    </aside>
  );
}
