"use client";

import { useEffect, useRef, useState } from "react";
import { api, ApiError, formatRupees, formatTime } from "@/lib/api";
import type { Order } from "@/lib/types";

const POLL_INTERVAL_MS = 10_000;

function isTerminalStatus(status: Order["status"]): boolean {
  return status === "DELIVERED" || status === "CANCELLED";
}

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
  const [pollState, setPollState] = useState<"polling" | "done" | "idle">(
    isTerminalStatus(order.status) ? "done" : "idle"
  );
  const inFlightRef = useRef(false);
  const onOrderUpdatedRef = useRef(onOrderUpdated);

  useEffect(() => {
    onOrderUpdatedRef.current = onOrderUpdated;
  }, [onOrderUpdated]);

  useEffect(() => {
    if (isTerminalStatus(order.status)) {
      setPollState("done");
      return;
    }

    let cancelled = false;
    let intervalId: ReturnType<typeof setInterval> | null = null;
    setPollState("polling");

    const stopPolling = () => {
      if (intervalId !== null) {
        clearInterval(intervalId);
        intervalId = null;
      }
    };

    const fetchLatest = async () => {
      if (cancelled || inFlightRef.current) return;
      inFlightRef.current = true;
      try {
        const next = await api.getOrder(token, order.order_id);
        if (cancelled) return;
        setError(null);
        onOrderUpdatedRef.current(next);
        if (isTerminalStatus(next.status)) {
          setPollState("done");
          stopPolling();
        }
      } catch (err) {
        if (cancelled) return;
        setError(
          err instanceof ApiError ? err.message : "Could not refresh order status. Retrying shortly."
        );
      } finally {
        inFlightRef.current = false;
      }
    };

    void fetchLatest();
    intervalId = setInterval(() => {
      void fetchLatest();
    }, POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      stopPolling();
      inFlightRef.current = false;
    };
  }, [order.order_id, order.status, token]);

  async function handleCancel() {
    setBusy(true);
    setError(null);
    try {
      const updated = await api.cancelOrder(token, order.order_id);
      onOrderUpdatedRef.current(updated);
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
            {pollState === "polling" && (
              <span className="text-[11px] text-muted">auto refresh</span>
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
