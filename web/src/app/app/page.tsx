"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Image from "next/image";
import { useRouter } from "next/navigation";
import { Mic, Send, ShoppingBag, X } from "lucide-react";
import { createClient } from "@/lib/supabase/client";
import { BrowsePanel } from "@/components/BrowsePanel";
import { CartPanel } from "@/components/CartPanel";
import { HomePanel } from "@/components/HomePanel";
import { OrdersPanel } from "@/components/OrdersPanel";
import { PlaceMenuPanel } from "@/components/PlaceMenuPanel";
import { ProfilePanel } from "@/components/ProfilePanel";
import { ParallaxBackdrop } from "@/components/ParallaxBackdrop";
import { ThemeSelector } from "@/components/ThemeSelector";
import { ToolTraceRow } from "@/components/ToolTraceRow";
import { api, ApiError, emptyGate, formatRupees, formatTime } from "@/lib/api";
import type {
  Cart,
  ChatCard,
  ChatMessage,
  GateState,
  Order,
  OrderPreview,
  ToolTraceEntry,
  UserProfile,
} from "@/lib/types";

type Tab = "home" | "chat" | "browse" | "orders" | "profile";

const EMPTY_CART: Cart = {
  restaurant_id: null,
  restaurant_name: null,
  items: [],
  item_count: 0,
  total: 0,
  eta_minutes: 0,
};

const STARTER_PROMPTS = [
  "something spicy under 300 in 30 minutes",
  "a light lunch under 250",
  "biryani for two",
  "something nice",
];

function uid(prefix: string) {
  return `${prefix}_${Math.random().toString(36).slice(2, 10)}`;
}

export default function HomePage() {
  const router = useRouter();
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [booting, setBooting] = useState(true);
  const [tab, setTab] = useState<Tab>("chat");
  const [selectedRestaurantId, setSelectedRestaurantId] = useState<string | null>(null);
  const [previousTab, setPreviousTab] = useState<Tab>("home");
  const [isOffline, setIsOffline] = useState(false);

  const [cart, setCart] = useState<Cart>(EMPTY_CART);
  const [orders, setOrders] = useState<Order[]>([]);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [gateState, setGateState] = useState<GateState>(emptyGate());

  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [busyCart, setBusyCart] = useState(false);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [mobileCartOpen, setMobileCartOpen] = useState(false);
  const [voiceSupported, setVoiceSupported] = useState(false);
  const [listening, setListening] = useState(false);

  const endOfChatRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const win = window as unknown as {
      SpeechRecognition?: unknown;
      webkitSpeechRecognition?: unknown;
    };
    setVoiceSupported(Boolean(win.SpeechRecognition || win.webkitSpeechRecognition));
    setIsOffline(!navigator.onLine);
    const goOffline = () => setIsOffline(true);
    const goOnline = () => setIsOffline(false);
    window.addEventListener("offline", goOffline);
    window.addEventListener("online", goOnline);
    return () => {
      window.removeEventListener("offline", goOffline);
      window.removeEventListener("online", goOnline);
    };
  }, []);

  const refreshWorkspace = useCallback(async (activeToken: string) => {
    const [profileRes, cartRes, ordersRes] = await Promise.all([
      api.getProfile(activeToken),
      api.getCart(activeToken),
      api.listOrders(activeToken),
    ]);
    setUser(profileRes);
    setCart(cartRes);
    setOrders(ordersRes.orders);
  }, []);

  useEffect(() => {
    const supabase = createClient();
    let alive = true;
    void supabase.auth.getSession().then(async ({ data, error }) => {
      const accessToken = data.session?.access_token;
      try {
        if (error) throw error;
        if (accessToken) {
          await refreshWorkspace(accessToken);
          if (alive) setToken(accessToken);
        }
      } catch {
        if (alive) await supabase.auth.signOut({ scope: "local" });
      } finally {
        if (alive) setBooting(false);
      }
    });
    const { data: listener } = supabase.auth.onAuthStateChange((event, session) => {
      if (event === "SIGNED_OUT") {
        setToken(null);
        setUser(null);
        setCart(EMPTY_CART);
        setOrders([]);
      } else if (session) {
        setToken(session.access_token);
      }
    });
    return () => {
      alive = false;
      listener.subscription.unsubscribe();
    };
  }, [refreshWorkspace]);

  useEffect(() => {
    if (!booting && (!token || !user)) router.replace("/login");
  }, [booting, router, token, user]);

  useEffect(() => {
    endOfChatRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  async function handleSignOut() {
    await createClient().auth.signOut({ scope: "local" });
    setToken(null);
    setUser(null);
    setCart(EMPTY_CART);
    setOrders([]);
    setMessages([]);
    setSelectedRestaurantId(null);
    setGateState(emptyGate());
    setBannerError(null);
  }

  function openMenu(restaurantId: string) {
    setPreviousTab(tab);
    setSelectedRestaurantId(restaurantId);
  }

  const sendTurn = useCallback(
    async (text: string, action: "confirm" | "change" | null = null) => {
      if (!token || sending) return;
      const trimmed = text.trim();
      if (!trimmed && !action) return;

      setBannerError(null);
      setSending(true);

      const userLabel =
        action === "confirm"
          ? gateState.requires_high_value_ack && gateState.yes_count >= 1
            ? "Yes, confirm high-value order"
            : "Confirm order"
          : action === "change"
          ? "Change this order"
          : trimmed;

      const userMsg: ChatMessage = {
        id: uid("usr"),
        role: "user",
        content: userLabel,
        timestamp: new Date().toISOString(),
      };
      const assistantId = uid("ast");
      const assistantMsg: ChatMessage = {
        id: assistantId,
        role: "assistant",
        content: "",
        traces: [],
        timestamp: new Date().toISOString(),
      };

      const historyPayload = messages.slice(-10).map((m) => ({
        role: m.role,
        content: m.content,
      }));

      setMessages((prev) => [...prev, userMsg, assistantMsg]);
      if (!action) setInput("");

      try {
        await api.streamChat(
          token,
          {
            message: action ? "" : trimmed,
            action,
            history: historyPayload,
            gate_state: gateState,
          },
          (eventName, data) => {
            if (eventName === "tool_call") {
              const entry: ToolTraceEntry = {
                id: uid("tc"),
                name: String(data.name || "tool"),
                callSummary: String(data.summary || data.name || "called tool"),
                arguments: (data.arguments as Record<string, unknown>) || {},
              };
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId ? { ...m, traces: [...(m.traces || []), entry] } : m
                )
              );
            } else if (eventName === "tool_result") {
              const resultObj = (data.result as Record<string, unknown>) || {};
              const isErr = Boolean(resultObj && "error" in resultObj);
              setMessages((prev) =>
                prev.map((m) => {
                  if (m.id !== assistantId) return m;
                  const traces = [...(m.traces || [])];
                  const idx = traces
                    .map((t) => t.name)
                    .lastIndexOf(String(data.name || ""));
                  if (idx >= 0) {
                    traces[idx] = {
                      ...traces[idx],
                      resultSummary: String(data.summary || "done"),
                      result: resultObj,
                      isError: isErr,
                    };
                  } else {
                    traces.push({
                      id: uid("tr"),
                      name: String(data.name || "tool"),
                      callSummary: String(data.name || "tool"),
                      resultSummary: String(data.summary || "done"),
                      result: resultObj,
                      isError: isErr,
                    });
                  }
                  return { ...m, traces };
                })
              );
            } else if (eventName === "cards" && Array.isArray(data.cards)) {
              const incoming = data.cards as ChatCard[];
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId ? { ...m, cards: [...(m.cards || []), ...incoming] } : m
                )
              );
            } else if (eventName === "cart_update" && data.cart) {
              setCart(data.cart as Cart);
            } else if (eventName === "preview" && data.preview) {
              const prv = data.preview as OrderPreview;
              setMessages((prev) =>
                prev.map((m) => (m.id === assistantId ? { ...m, preview: prv } : m))
              );
            } else if (eventName === "order_placed" && data.order) {
              const ord = data.order as Order;
              setOrders((prev) => [ord, ...prev.filter((o) => o.order_id !== ord.order_id)]);
              setMessages((prev) =>
                prev.map((m) => (m.id === assistantId ? { ...m, orderPlaced: ord } : m))
              );
            } else if (eventName === "gate" && data.gate_state) {
              setGateState(data.gate_state as GateState);
            } else if (eventName === "text" && data.delta) {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantId ? { ...m, content: m.content + String(data.delta) } : m
                )
              );
            } else if (eventName === "done") {
              if (data.gate_state) setGateState(data.gate_state as GateState);
              if (data.model) {
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === assistantId ? { ...m, model: String(data.model) } : m
                  )
                );
              }
            }
          }
        );
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.message
            : "Lost connection to the server while waiting for Genie.";
        setMessages((prev) =>
          prev.map((m) => (m.id === assistantId ? { ...m, content: msg } : m))
        );
      } finally {
        setSending(false);
      }
    },
    [token, sending, messages, gateState]
  );

  async function handleCartAdd(dishId: string) {
    if (!token) return;
    setBusyCart(true);
    setBannerError(null);
    try {
      const next = await api.addToCart(token, dishId, 1, false);
      setCart(next);
      setGateState(emptyGate());
    } catch (err) {
      setBannerError(err instanceof ApiError ? err.message : "Could not add dish to cart.");
    } finally {
      setBusyCart(false);
    }
  }

  async function handleCartQty(dishId: string, nextQty: number) {
    if (!token) return;
    setBusyCart(true);
    setBannerError(null);
    try {
      const next = await api.addToCart(token, dishId, nextQty, true);
      setCart(next);
      setGateState(emptyGate());
    } catch (err) {
      setBannerError(err instanceof ApiError ? err.message : "Could not update quantity.");
    } finally {
      setBusyCart(false);
    }
  }

  async function handleCartRemove(dishId: string) {
    if (!token) return;
    setBusyCart(true);
    setBannerError(null);
    try {
      const next = await api.removeFromCart(token, dishId);
      setCart(next);
      setGateState(emptyGate());
    } catch (err) {
      setBannerError(err instanceof ApiError ? err.message : "Could not remove item.");
    } finally {
      setBusyCart(false);
    }
  }

  async function handleCartClear() {
    if (!token) return;
    setBusyCart(true);
    setBannerError(null);
    try {
      const next = await api.clearCart(token);
      setCart(next);
      setGateState(emptyGate());
    } catch (err) {
      setBannerError(err instanceof ApiError ? err.message : "Could not clear cart.");
    } finally {
      setBusyCart(false);
    }
  }

  async function handleManualPreview() {
    if (!token) return;
    setBusyCart(true);
    setBannerError(null);
    try {
      const preview = await api.previewOrder(token);
      setGateState(
        preview.gate_state ?? {
          status: "previewed",
          confirmation_id: preview.confirmation_id,
          cart_hash: preview.cart_hash,
          total: preview.total,
          requires_high_value_ack: preview.requires_high_value_ack,
          yes_count: 0,
          restaurant_name: preview.restaurant_name,
          eta_minutes: preview.eta_minutes,
        }
      );
      setMessages((prev) => [
        ...prev,
        {
          id: uid("ast"),
          role: "assistant",
          content: preview.requires_high_value_ack
            ? `${preview.restaurant_name}, ${formatRupees(preview.total)} total, about ${preview.eta_minutes} min. Because this is above ₹2,000, confirm twice to place it.`
            : `${preview.restaurant_name}, ${formatRupees(preview.total)} total, about ${preview.eta_minutes} min. Order it?`,
          preview,
          model: "server-preview",
          timestamp: new Date().toISOString(),
        },
      ]);
      setTab("chat");
      setMobileCartOpen(false);
    } catch (err) {
      setBannerError(err instanceof ApiError ? err.message : "Could not preview order.");
    } finally {
      setBusyCart(false);
    }
  }

  function startVoiceInput() {
    const win = window as unknown as {
      SpeechRecognition?: new () => {
        lang: string;
        interimResults: boolean;
        onresult: (e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
        onerror: () => void;
        onend: () => void;
        start: () => void;
      };
      webkitSpeechRecognition?: new () => {
        lang: string;
        interimResults: boolean;
        onresult: (e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
        onerror: () => void;
        onend: () => void;
        start: () => void;
      };
    };
    const Rec = win.SpeechRecognition || win.webkitSpeechRecognition;
    if (!Rec || listening) return;
    try {
      const rec = new Rec();
      rec.lang = "en-IN";
      rec.interimResults = false;
      rec.onresult = (event) => {
        const transcript = event.results?.[0]?.[0]?.transcript || "";
        if (transcript) {
          setInput((prev) => (prev ? `${prev} ${transcript}` : transcript));
        }
      };
      rec.onerror = () => setListening(false);
      rec.onend = () => setListening(false);
      setListening(true);
      rec.start();
    } catch {
      setListening(false);
    }
  }

  const handleOrderUpdated = useCallback((updated: Order) => {
    setOrders((prev) => prev.map((o) => (o.order_id === updated.order_id ? updated : o)));
  }, []);

  if (booting) {
    return (
      <div className="min-h-screen bg-paper flex items-center justify-center">
        <span className="text-sm text-muted">Loading workspace...</span>
      </div>
    );
  }

  if (!token || !user) {
    return (
      <div className="min-h-screen bg-paper flex items-center justify-center">
        <span className="text-sm text-muted">Loading workspace...</span>
      </div>
    );
  }

  const activePreviewId = gateState.status === "previewed" ? gateState.confirmation_id : null;

  return (
    <div className="app-shell min-h-screen bg-paper flex flex-col">
      <ParallaxBackdrop />
      {/* Top navigation */}
      <header className="sticky top-0 z-30 bg-surface border-b border-hairline">
        <div className="max-w-6xl mx-auto px-4 md:px-6 h-14 flex items-center justify-between gap-4">
          <div className="flex items-center gap-6 min-w-0">
            <button
              type="button"
              onClick={() => setTab("chat")}
              className="flex items-center gap-2 shrink-0"
            >
              <Image
                src="/twiggy-genie-mark.svg"
                alt=""
                width={32}
                height={32}
                className="h-7 w-7 rounded-full bg-[#F7F4EE] p-0.5"
              />
              <span className="font-semibold tracking-tight text-[15px] text-ink">Twiggy Genie</span>
            </button>

            <nav aria-label="Primary navigation" className="flex items-center gap-4 md:gap-5 h-14 overflow-x-auto">
              {(
                [
                  ["home", "Nearby"],
                  ["chat", "Chat"],
                  ["browse", "Browse"],
                  ["orders", `Orders${orders.length > 0 ? ` (${orders.length})` : ""}`],
                  ["profile", "Profile"],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => {
                    setSelectedRestaurantId(null);
                    setTab(key);
                  }}
                  aria-current={tab === key && !selectedRestaurantId ? "page" : undefined}
                  className={`h-full text-sm font-medium border-b-2 transition-colors whitespace-nowrap focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent ${
                    tab === key && !selectedRestaurantId
                      ? "border-accent text-ink"
                      : "border-transparent text-muted hover:text-ink"
                  }`}
                >
                  {label}
                </button>
              ))}
            </nav>
          </div>

          <div className="flex items-center gap-3 shrink-0">
            <ThemeSelector />
            <span className="hidden md:inline-block text-xs text-muted">
              {user.city} · {user.diet}
              {user.allergens.length > 0 ? ` · no ${user.allergens.join(", ")}` : ""}
            </span>

            <button
              type="button"
              onClick={() => setMobileCartOpen(true)}
              className="lg:hidden inline-flex items-center gap-1.5 h-8 px-2.5 rounded border border-hairline bg-paper text-xs font-medium tabular-nums"
            >
              <ShoppingBag className="w-3.5 h-3.5" />
              {cart.item_count}
            </button>

            <button
              type="button"
              onClick={handleSignOut}
              className="text-xs text-muted hover:text-ink transition-colors"
            >
              Sign out
            </button>
          </div>
        </div>
      </header>

      {isOffline && (
        <div role="status" className="bg-ink text-paper text-xs text-center py-2 px-4">
          You are offline. Reconnect to search places, chat with Genie, or confirm orders.
        </div>
      )}

      {bannerError && (
        <div className="max-w-6xl w-full mx-auto px-4 md:px-6 pt-3">
          <div className="p-3 rounded border border-danger/30 bg-dangerSoft text-danger text-xs flex items-center justify-between gap-3">
            <span>{bannerError}</span>
            <button
              type="button"
              onClick={() => setBannerError(null)}
              className="text-danger/70 hover:text-danger"
              aria-label="Dismiss error"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}

      {/* Main layout */}
      <main className="flex-1 max-w-6xl w-full mx-auto px-4 md:px-6 py-5 grid lg:grid-cols-12 gap-6 items-start">
        <div className="lg:col-span-8 min-w-0">
          {selectedRestaurantId ? (
            <PlaceMenuPanel
              token={token}
              restaurantId={selectedRestaurantId}
              busyCart={busyCart || sending}
              onBack={() => {
                setSelectedRestaurantId(null);
                setTab(previousTab);
              }}
              onAddDish={handleCartAdd}
            />
          ) : tab === "home" ? (
            <HomePanel
              token={token}
              user={user}
              busyCart={busyCart || sending}
              onUserUpdated={(next) => {
                setUser(next);
                setGateState(emptyGate());
                void api.getCart(token).then(setCart);
              }}
              onOpenMenu={openMenu}
              onAddDish={handleCartAdd}
            />
          ) : null}

          {!selectedRestaurantId && tab === "chat" && (
            <div className="bg-surface border border-hairline rounded-lg flex flex-col min-h-[calc(100vh-8rem)] max-h-[calc(100vh-6rem)]">
              <div className="flex-1 overflow-y-auto px-5 py-5 space-y-5">
                {messages.length === 0 ? (
                  <div className="max-w-lg py-6 space-y-4">
                    <h1 className="text-xl font-semibold tracking-tight text-ink">
                      What would you like to eat?
                    </h1>
                    <p className="text-sm text-secondary leading-relaxed">
                      Tell me what you want, a price limit, or an arrival window. I search open
                      restaurants in {user.city}, check your {user.diet} profile
                      {user.allergens.length > 0 ? ` and avoid ${user.allergens.join(", ")}` : ""},
                      and wait for your yes before placing anything.
                    </p>
                    <div className="flex flex-wrap gap-2 pt-2">
                      {STARTER_PROMPTS.map((sample) => (
                        <button
                          key={sample}
                          type="button"
                          onClick={() => void sendTurn(sample)}
                          className="text-xs px-3 py-1.5 rounded border border-hairline bg-paper text-secondary hover:border-accent hover:text-accent transition-colors"
                        >
                          {sample}
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  messages.map((m) => (
                    <div
                      key={m.id}
                      className={`space-y-1.5 ${
                        m.role === "user" ? "pl-8 md:pl-16 flex flex-col items-end" : "pr-4 md:pr-10"
                      }`}
                    >
                      {m.role === "user" ? (
                        <div className="bg-subtle border border-hairline rounded-lg px-3.5 py-2.5 text-sm text-ink max-w-full">
                          {m.content}
                        </div>
                      ) : (
                        <div className="space-y-2 max-w-2xl w-full">
                          {m.traces && m.traces.length > 0 && (
                            <div className="space-y-0.5 mb-1">
                              {m.traces.map((tr) => (
                                <ToolTraceRow key={tr.id} trace={tr} />
                              ))}
                            </div>
                          )}

                          {m.content ? (
                            <p className="text-[15px] leading-relaxed text-ink whitespace-pre-wrap">
                              {m.content}
                            </p>
                          ) : sending ? (
                            <span className="text-xs text-muted">Checking open restaurants...</span>
                          ) : null}

                          {m.cards && m.cards.length > 0 && (
                            <div className="grid sm:grid-cols-2 gap-2 pt-1">
                              {m.cards.map((card, cIdx) =>
                                card.kind === "dish" ? (
                                  <div
                                    key={`${card.dish_id}_${cIdx}`}
                                    className="rounded-lg border border-hairline bg-paper p-3 flex flex-col justify-between gap-2"
                                  >
                                    <div className="space-y-1">
                                      <div className="flex items-start justify-between gap-2">
                                        <span className="text-xs font-semibold text-ink leading-snug">
                                          {card.name}
                                        </span>
                                        <span className="text-xs font-semibold text-ink tabular-nums shrink-0">
                                          {formatRupees(card.price)}
                                        </span>
                                      </div>
                                      <div className="text-[11px] text-muted flex flex-wrap items-center gap-1.5 tabular-nums">
                                        <span>{card.restaurant_name}</span>
                                        <span>· {card.eta_minutes} min</span>
                                        {card.badge && (
                                          <span
                                            className={`px-1 py-px rounded border text-[10px] font-medium ${
                                              card.badge === "popular"
                                                ? "border-accent-border bg-accent-soft text-accent"
                                                : "border-hairline bg-surface text-muted"
                                            }`}
                                          >
                                            {card.badge}
                                          </span>
                                        )}
                                      </div>
                                      {card.reason && (
                                        <p className="text-[11px] text-secondary leading-snug">
                                          {card.reason}
                                        </p>
                                      )}
                                    </div>
                                    <div className="flex items-center justify-between pt-1.5 border-t border-hairline">
                                      <button
                                        type="button"
                                        onClick={() => openMenu(card.restaurant_id)}
                                        className="text-[11px] text-muted hover:text-ink underline-offset-2 hover:underline"
                                      >
                                        Menu
                                      </button>
                                      <button
                                        type="button"
                                        disabled={busyCart || sending}
                                        onClick={() => void handleCartAdd(card.dish_id)}
                                        className="h-6 px-2 rounded border border-hairline bg-surface text-[11px] font-medium text-ink hover:border-accent hover:text-accent disabled:opacity-50"
                                      >
                                        Add
                                      </button>
                                    </div>
                                  </div>
                                ) : (
                                  <div
                                    key={`${card.id}_${cIdx}`}
                                    className="rounded-lg border border-hairline bg-paper p-3 space-y-1.5"
                                  >
                                    <div className="flex items-start justify-between gap-2">
                                      <span className="text-xs font-semibold text-ink leading-snug">
                                        {card.name}
                                      </span>
                                      <span
                                        className={`text-[10px] px-1.5 py-0.5 rounded border shrink-0 font-medium ${
                                          card.orderable
                                            ? "border-accent-border bg-accent-soft text-accent"
                                            : "border-hairline bg-surface text-muted"
                                        }`}
                                      >
                                        {card.label}
                                      </span>
                                    </div>
                                    <div className="text-[11px] text-muted flex flex-wrap gap-x-2 tabular-nums">
                                      <span>{card.distance_km.toFixed(2)} km</span>
                                      {card.cuisine && <span>{card.cuisine}</span>}
                                      {card.rating !== null ? (
                                        <span>★ {card.rating.toFixed(1)}</span>
                                      ) : (
                                        <span>no rating</span>
                                      )}
                                    </div>
                                    {card.orderable && card.restaurant_id && (
                                      <button
                                        type="button"
                                        onClick={() => openMenu(card.restaurant_id as string)}
                                        className="text-[11px] font-medium text-accent hover:underline"
                                      >
                                        View menu
                                      </button>
                                    )}
                                  </div>
                                )
                              )}
                            </div>
                          )}

                          {m.preview && (
                            <div className="mt-2 rounded-lg border border-hairline bg-paper p-4 space-y-3">
                              <div className="flex items-start justify-between gap-3">
                                <div>
                                  <div className="text-sm font-semibold text-ink">
                                    Order preview · {m.preview.restaurant_name}
                                  </div>
                                  <div className="text-xs text-muted tabular-nums mt-0.5">
                                    About {m.preview.eta_minutes} min (30 km/h from city centre) ·{" "}
                                    {m.preview.delivery_city}
                                  </div>
                                </div>
                                <div className="text-base font-semibold text-ink tabular-nums">
                                  {formatRupees(m.preview.total)}
                                </div>
                              </div>

                              <ul className="border-t border-hairline pt-2 space-y-1 text-xs text-secondary">
                                {m.preview.items.map((it) => (
                                  <li key={it.dish_id} className="flex justify-between">
                                    <span>
                                      {it.quantity} × {it.name}
                                    </span>
                                    <span className="tabular-nums">
                                      {formatRupees(it.line_total)}
                                    </span>
                                  </li>
                                ))}
                              </ul>

                              {m.preview.warnings.length > 0 && (
                                <div className="space-y-1 text-xs text-accent">
                                  {m.preview.warnings.map((w) => (
                                    <p key={w}>{w}</p>
                                  ))}
                                </div>
                              )}

                              {activePreviewId === m.preview.confirmation_id ? (
                                <div className="flex flex-wrap items-center gap-2 pt-1">
                                  <button
                                    type="button"
                                    disabled={sending}
                                    onClick={() => void sendTurn("", "confirm")}
                                    className="h-9 px-4 rounded bg-accent hover:bg-accent-hover disabled:opacity-50 text-paper text-xs font-medium transition-colors"
                                  >
                                    {gateState.requires_high_value_ack && gateState.yes_count >= 1
                                      ? "Confirm again (over ₹2,000)"
                                      : "Confirm"}
                                  </button>
                                  <button
                                    type="button"
                                    disabled={sending}
                                    onClick={() => void sendTurn("", "change")}
                                    className="h-9 px-4 rounded border border-hairline bg-surface hover:border-muted text-secondary text-xs font-medium transition-colors"
                                  >
                                    Change
                                  </button>
                                  <span className="text-[11px] text-muted font-mono ml-auto">
                                    {m.preview.confirmation_id}
                                  </span>
                                </div>
                              ) : (
                                <div className="text-[11px] text-muted">
                                  {gateState.status === "placed"
                                    ? "Confirmed and placed."
                                    : "Preview closed. Ask Genie to update or preview again."}
                                </div>
                              )}
                            </div>
                          )}

                          {m.orderPlaced && (
                            <div className="mt-2 rounded-lg border border-safe/30 bg-surface p-3.5 flex items-center justify-between gap-3">
                              <div className="text-xs">
                                <div className="font-semibold text-safe">
                                  Order placed · {m.orderPlaced.order_id}
                                </div>
                                <div className="text-muted mt-0.5 tabular-nums">
                                  {formatRupees(m.orderPlaced.total)} · ETA{" "}
                                  {m.orderPlaced.eta_minutes} min
                                </div>
                              </div>
                              <button
                                type="button"
                                onClick={() => setTab("orders")}
                                className="h-8 px-3 rounded border border-hairline bg-paper text-xs font-medium text-ink hover:border-accent hover:text-accent transition-colors"
                              >
                                Track order
                              </button>
                            </div>
                          )}

                          <div className="text-[11px] text-muted flex items-center gap-2">
                            <span>{formatTime(m.timestamp)}</span>
                            {m.model && <span className="font-mono">{m.model}</span>}
                          </div>
                        </div>
                      )}
                    </div>
                  ))
                )}
                <div ref={endOfChatRef} />
              </div>

              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void sendTurn(input);
                }}
                className="border-t border-hairline p-3 flex items-center gap-2 bg-surface rounded-b-lg"
              >
                <input
                  type="text"
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  disabled={sending}
                  placeholder={
                    gateState.status === "previewed"
                      ? gateState.requires_high_value_ack && gateState.yes_count >= 1
                        ? "Type yes to place this high-value order, or ask for a change..."
                        : "Type yes to confirm, or ask to swap or adjust..."
                      : "Ask for a dish, spice level, price limit, or time..."
                  }
                  className="flex-1 h-10 px-3 rounded border border-hairline bg-paper text-sm text-ink placeholder:text-muted focus:outline-none focus:border-accent disabled:opacity-60"
                />
                {voiceSupported && (
                  <button
                    type="button"
                    onClick={startVoiceInput}
                    disabled={sending}
                    aria-label="Speak your order"
                    className={`h-10 w-10 rounded border flex items-center justify-center transition-colors ${
                      listening
                        ? "border-accent bg-accent-soft text-accent"
                        : "border-hairline bg-paper text-secondary hover:text-ink"
                    }`}
                  >
                    <Mic className="w-4 h-4" />
                  </button>
                )}
                <button
                  type="submit"
                  disabled={sending || !input.trim()}
                  aria-label="Send message"
                  className="h-10 px-4 rounded bg-accent hover:bg-accent-hover disabled:opacity-50 text-paper text-sm font-medium inline-flex items-center gap-1.5 transition-colors"
                >
                  <Send className="w-3.5 h-3.5" />
                  <span className="hidden sm:inline">Send</span>
                </button>
              </form>
            </div>
          )}

          {!selectedRestaurantId && tab === "browse" && (
            <BrowsePanel
              token={token}
              user={user}
              busyCart={busyCart}
              onAddDish={handleCartAdd}
            />
          )}

          {!selectedRestaurantId && tab === "orders" && (
            <OrdersPanel
              token={token}
              orders={orders}
              onRefresh={async () => {
                const res = await api.listOrders(token);
                setOrders(res.orders);
              }}
              onOrderUpdated={handleOrderUpdated}
            />
          )}

          {!selectedRestaurantId && tab === "profile" && (
            <ProfilePanel
              token={token}
              user={user}
              orders={orders}
              messages={messages}
              onSaved={(next) => {
                setUser(next);
                setGateState(emptyGate());
                void api.getCart(token).then(setCart);
              }}
            />
          )}
        </div>

        {/* Sticky cart rail (desktop) */}
        <div className="hidden lg:block lg:col-span-4 sticky top-[4.75rem]">
          <CartPanel
            cart={cart}
            user={user}
            busy={busyCart || sending}
            hasActivePreview={gateState.status === "previewed"}
            onUpdateQty={handleCartQty}
            onRemove={handleCartRemove}
            onClear={handleCartClear}
            onPreview={handleManualPreview}
          />
        </div>
      </main>

      {/* Mobile cart sheet */}
      {mobileCartOpen && (
        <div className="lg:hidden fixed inset-0 z-50 bg-ink/40 flex justify-end">
          <div className="w-full max-w-sm bg-paper h-full p-4 flex flex-col gap-3 overflow-y-auto">
            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => setMobileCartOpen(false)}
                className="h-8 px-2.5 rounded border border-hairline bg-surface text-xs text-secondary inline-flex items-center gap-1"
              >
                <X className="w-3.5 h-3.5" />
                Close
              </button>
            </div>
            <CartPanel
              cart={cart}
              user={user}
              busy={busyCart || sending}
              hasActivePreview={gateState.status === "previewed"}
              onUpdateQty={handleCartQty}
              onRemove={handleCartRemove}
              onClear={handleCartClear}
              onPreview={handleManualPreview}
            />
          </div>
        </div>
      )}
    </div>
  );
}
