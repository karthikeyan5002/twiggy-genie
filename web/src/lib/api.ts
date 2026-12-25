import type {
  ApiErrorPayload,
  Cart,
  Diet,
  DishSearchResult,
  GateState,
  GeocodedLocation,
  HealthInfo,
  MetaInfo,
  NearbyPlacesResponse,
  Order,
  OrderPreview,
  RecommendationsResponse,
  RestaurantMenuResponse,
  UserProfile,
} from "./types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "http://localhost:8000";

export class ApiError extends Error {
  payload?: ApiErrorPayload;
  status: number;

  constructor(message: string, status: number, payload?: ApiErrorPayload) {
    super(message);
    this.status = status;
    this.payload = payload;
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  const resp = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    cache: "no-store",
  });

  if (!resp.ok) {
    let payload: ApiErrorPayload | undefined;
    let message = `Request failed (${resp.status}).`;
    try {
      const data = await resp.json();
      if (data?.error?.message) {
        payload = data.error;
        message = data.error.message;
      } else if (typeof data?.detail === "string") {
        message = data.detail;
      }
    } catch {
      // ignore non-JSON error body
    }
    throw new ApiError(message, resp.status, payload);
  }
  return (await resp.json()) as T;
}

export const api = {
  health: () => request<HealthInfo>("/health"),
  meta: () => request<MetaInfo>("/api/meta"),

  signup: (body: {
    email: string;
    password: string;
    display_name: string;
    city: string;
    address: string;
    diet: Diet;
    allergens: string[];
    budget: number | null;
  }) => request<{ token: string; user: UserProfile }>("/api/auth/signup", { method: "POST", body: JSON.stringify(body) }),

  login: (body: { email: string; password: string }) =>
    request<{ token: string; user: UserProfile }>("/api/auth/login", { method: "POST", body: JSON.stringify(body) }),

  logout: (token: string) =>
    request<{ ok: boolean; revoked: boolean }>("/api/auth/logout", { method: "POST" }, token),

  createGuestToken: (body: {
    diet: Diet;
    allergens: string[];
    city: string;
    budget: number | null;
  }) =>
    request<{ token: string; user: UserProfile }>("/api/eval/token", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  getProfile: (token: string) => request<UserProfile>("/api/profile", {}, token),

  updateProfile: (
    token: string,
    body: {
      display_name?: string;
      city?: string;
      address?: string;
      lat?: number;
      lng?: number;
      diet?: Diet;
      allergens?: string[];
      budget?: number | null;
      clear_budget?: boolean;
    }
  ) =>
    request<UserProfile>(
      "/api/profile",
      { method: "PATCH", body: JSON.stringify(body) },
      token
    ),

  geocodePlace: (token: string, q: string) =>
    request<GeocodedLocation>(`/api/places/geocode?q=${encodeURIComponent(q)}`, {}, token),

  nearbyPlaces: (
    token: string,
    params: {
      lat?: number | null;
      lng?: number | null;
      city?: string;
      cuisine?: string;
      radius_m?: number;
      include_osm?: boolean;
      include_demo?: boolean;
      limit?: number;
    }
  ) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    });
    return request<NearbyPlacesResponse>(`/api/places/nearby?${qs.toString()}`, {}, token);
  },

  recommendations: (token: string, params: { q?: string; max_price?: number; limit?: number } = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    });
    return request<RecommendationsResponse>(`/api/recommendations?${qs.toString()}`, {}, token);
  },

  getMenu: (token: string, restaurantId: string, safeOnly = false) =>
    request<RestaurantMenuResponse>(
      `/api/restaurants/${encodeURIComponent(restaurantId)}/menu?safe_only=${safeOnly}`,
      {},
      token
    ),

  search: (token: string, params: Record<string, string | number | boolean | undefined>) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== "" && v !== null) qs.set(k, String(v));
    });
    return request<{ count: number; results: DishSearchResult[] }>(
      `/api/search?${qs.toString()}`,
      {},
      token
    );
  },

  getCart: (token: string) => request<Cart>("/api/cart", {}, token),

  addToCart: (token: string, dish_id: string, quantity = 1, replace_quantity = false) =>
    request<Cart>(
      "/api/cart/items",
      { method: "POST", body: JSON.stringify({ dish_id, quantity, replace_quantity }) },
      token
    ),

  removeFromCart: (token: string, dish_id: string) =>
    request<Cart>(`/api/cart/items/${encodeURIComponent(dish_id)}`, { method: "DELETE" }, token),

  clearCart: (token: string) => request<Cart>("/api/cart", { method: "DELETE" }, token),

  previewOrder: (token: string) =>
    request<OrderPreview>("/api/orders/preview", { method: "POST" }, token),

  placeOrder: (token: string, confirmation_id: string, high_value_ack = false) =>
    request<Order>(
      "/api/orders/place",
      { method: "POST", body: JSON.stringify({ confirmation_id, high_value_ack }) },
      token
    ),

  listOrders: (token: string) => request<{ count: number; orders: Order[] }>("/api/orders", {}, token),

  getOrder: (token: string, orderId: string) =>
    request<Order>(`/api/orders/${encodeURIComponent(orderId)}`, {}, token),

  cancelOrder: (token: string, orderId: string) =>
    request<Order>(`/api/orders/${encodeURIComponent(orderId)}/cancel`, { method: "POST" }, token),

  async streamChat(
    token: string,
    payload: {
      message: string;
      action?: "confirm" | "change" | null;
      history: Array<{ role: "user" | "assistant"; content: string }>;
      gate_state: GateState | Record<string, unknown>;
    },
    onEvent: (eventName: string, data: Record<string, unknown>) => void
  ): Promise<void> {
    const resp = await fetch(`${API_BASE}/api/chat`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify(payload),
    });

    if (!resp.ok || !resp.body) {
      let msg = `Could not reach Genie (${resp.status}).`;
      try {
        const j = await resp.json();
        if (j?.error?.message) msg = j.error.message;
      } catch {
        // ignore
      }
      throw new ApiError(msg, resp.status);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() || "";

      for (const chunk of chunks) {
        const lines = chunk.split("\n");
        let eventName = "message";
        let dataLine = "";
        for (const line of lines) {
          if (line.startsWith("event:")) {
            eventName = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            dataLine += line.slice(5).trim();
          }
        }
        if (dataLine) {
          try {
            onEvent(eventName, JSON.parse(dataLine));
          } catch {
            // ignore malformed frame
          }
        }
      }
    }
  },
};

export function formatRupees(value: number): string {
  return `₹${Number(value || 0).toLocaleString("en-IN")}`;
}

export function formatTime(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

export function emptyGate(): GateState {
  return {
    status: "idle",
    confirmation_id: null,
    cart_hash: null,
    total: 0,
    requires_high_value_ack: false,
    yes_count: 0,
    restaurant_name: null,
    eta_minutes: 0,
  };
}
