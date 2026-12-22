"use client";

import { useEffect, useState } from "react";
import { API_BASE, api, ApiError, formatRupees, formatTime } from "@/lib/api";
import type { Order } from "@/lib/types";

interface OrdersPanelProps {
  token: string;
  orders: Order[];
  onRefresh: () => Promise<void>;
  onOrderUpdated: (updated: Order) => void;
}

function LiveOrderCard({
  token,
  order,
  onOrderUpdated,
}: {
  token: string;
  order: Order;
  onOrderUpdated: (updated: Order) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [streamState, setStreamState] = useState<"live" | "done" | "idle">("idle");

  useEffect(() => {
    if (order.status === "DELIVERED" || order.status === "CANCELLED") {
      setStreamState("done");
      return;
    }

    const url = `${API_BASE}/api/orders/${encodeURIComponent(order.order_id)}/stream?token=${encodeURIComponent(token)}`;
    const es = new EventSource(url);
    setStreamState("live");

    es.addEventListener("status", (ev) => {
      try {
        const next = JSON.parse((ev as MessageEvent).data) as Order;
        onOrderUpdated(next);
        if (next.status === "DELIVERED" || next.status === "CANCELLED") {
          setStreamState("done");
          es.close();
        }
      } catch {
        // ignore parse error
      }
    });

    es.onerror = () => {
      setStreamState("idle");
      es.close();
    };

    return () => {
      es.close();
    };
  }, [order.order_id, order.status, token, onOrderUpdated]);

  async function handleCancel() {
    setBusy(true);
    setError(null);
    try {
      const updated = await api.cancelOrder(token, order.order_id);
      onOrderUpdated(updated);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not cancel this order.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="bg-surface border border-hairline rounded-lg p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <h3 className="text-sm font-semibold text-ink">
              {order.restaurant_name ?? order.restaurant_id}
            </h3>
            <span
              className={`text-[11px] font-medium px-2 py-0.5 rounded border ${
                order.status === "CANCELLED"
                  ? "border-danger/30 bg-dangerSoft text-danger"
                  : order.status === "DELIVERED"
                  ? "border-safe/30 text-safe"
                  : "border-accent-border bg-accent-soft text-accent"
              }`}
            >
              {order.status.replace(/_/g, " ")}
            </span>
            {streamState === "live" && (
              <span className="text-[11px] text-muted">live updates</span>
            )}
          </div>
          <p className="text-xs text-muted mt-1 font-mono tabular-nums">
            {order.order_id} · placed {formatTime(order.placed_at)} · ETA {order.eta_minutes} min
          </p>
        </div>

        <div className="text-right">
          <div className="text-base font-semibold text-ink tabular-nums">
            {formatRupees(order.total)}
          </div>
          <div className="text-[11px] text-muted">{order.delivery_city}</div>
        </div>
      </div>

      <div className="border-t border-b border-hairline py-3 space-y-1.5 text-xs">
        {order.items.map((item) => (
          <div key={item.dish_id} className="flex justify-between text-secondary">
            <span>
              {item.quantity} × {item.name}
            </span>
            <span className="tabular-nums">{formatRupees(item.line_total)}</span>
          </div>
        ))}
        <div className="pt-2 text-[11px] text-muted">
          Delivering to: {order.delivery_address}
        </div>
      </div>

      <ol className="space-y-2">
        {order.timeline.map((step) => (
          <li key={step.status} className="flex items-start gap-3 text-xs">
            <span
              className={`w-2 h-2 rounded-full mt-1 shrink-0 ${
                step.status === "CANCELLED"
                  ? "bg-danger"
                  : step.reached
                  ? "bg-accent"
                  : "bg-hairline"
              }`}
            />
            <div className="flex-1 flex justify-between gap-2">
              <span className={step.reached ? "text-ink font-medium" : "text-muted"}>
                {step.label}
              </span>
              <span className="text-[11px] text-muted tabular-nums shrink-0">
                {step.at ? formatTime(step.at) : step.eta_at ? `est ${formatTime(step.eta_at)}` : ""}
              </span>
            </div>
          </li>
        ))}
      </ol>

      {error && (
        <div className="p-2.5 rounded border border-danger/30 bg-dangerSoft text-danger text-xs">
          {error}
        </div>
      )}

      {order.cancellable && (
        <div className="pt-1 flex justify-end">
          <button
            type="button"
            disabled={busy}
            onClick={handleCancel}
            className="h-8 px-3 rounded border border-hairline bg-paper text-xs font-medium text-secondary hover:text-danger hover:border-danger/40 disabled:opacity-50 transition-colors"
          >
            {busy ? "Cancelling..." : "Cancel order"}
          </button>
        </div>
      )}
    </div>
  );
}

export function OrdersPanel({ token, orders, onRefresh, onOrderUpdated }: OrdersPanelProps) {
  const [refreshing, setRefreshing] = useState(false);

  async function refresh() {
    setRefreshing(true);
    try {
      await onRefresh();
    } finally {
      setRefreshing(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-semibold text-ink tracking-tight">Orders</h2>
          <p className="text-xs text-muted">
            Status is derived from timestamps so tracking survives restarts. Cancellation closes once preparation begins.
          </p>
        </div>
        <button
          type="button"
          onClick={refresh}
          disabled={refreshing}
          className="h-8 px-3 rounded border border-hairline bg-surface text-xs font-medium text-secondary hover:text-ink disabled:opacity-50"
        >
          {refreshing ? "Refreshing..." : "Refresh"}
        </button>
      </div>

      {orders.length === 0 ? (
        <div className="bg-surface border border-hairline rounded-lg p-8 text-sm text-muted">
          You have not placed any orders yet. Start in Chat to build a verified cart and confirm an
          order.
        </div>
      ) : (
        <div className="space-y-4">
          {orders.map((order) => (
            <LiveOrderCard
              key={order.order_id}
              token={token}
              order={order}
              onOrderUpdated={onOrderUpdated}
            />
          ))}
        </div>
      )}
    </div>
  );
}
