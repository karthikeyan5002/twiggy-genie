export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";

export interface UserProfile {
  id: string;
  email?: string | null;
  display_name: string;
  city: string;
  address: string;
  lat?: number | null;
  lng?: number | null;
  diet: Diet;
  allergens: string[];
  budget?: number | null;
  is_eval: boolean;
  created_at: string;
}

export interface ApiErrorPayload {
  code: string;
  message: string;
  rule: string;
  next_step: string;
  details?: Record<string, unknown>;
}

export interface DishSearchResult {
  dish_id: string;
  dish_name: string;
  restaurant_id: string;
  restaurant_name: string;
  city: string;
  cuisine: string;
  price: number;
  eta_minutes: number;
  distance_km: number;
  spice_level: number;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  allergens: string[];
  rating: number;
  restaurant_rating: number;
  is_open: boolean;
  open_hours: string;
  safe_for_user: boolean;
  unsafe_reasons: string[];
}

export interface CartItem {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  spice_level: number;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  allergens: string[];
  prep_minutes: number;
  safe_for_user: boolean;
  unsafe_reasons: string[];
}

export interface Cart {
  user_id?: string;
  restaurant_id: string | null;
  restaurant_name: string | null;
  restaurant_city?: string | null;
  restaurant_is_open?: boolean | null;
  open_hours?: string | null;
  items: CartItem[];
  item_count: number;
  total: number;
  eta_minutes: number;
  updated_at?: string | null;
  over_budget?: boolean;
  requires_high_value_ack?: boolean;
}

export interface OrderPreview {
  confirmation_id: string;
  restaurant_id: string;
  restaurant_name: string;
  items: CartItem[];
  total: number;
  delivery_fee: number;
  tax: number;
  eta_minutes: number;
  delivery_address: string;
  delivery_city: string;
  cart_hash: string;
  requires_high_value_ack: boolean;
  over_budget: boolean;
  warnings: string[];
  expires_at: string;
  next_step: string;
  gate_state?: GateState & { signature: string; user_id: string };
}

export interface OrderTimelineStep {
  status: string;
  label: string;
  reached: boolean;
  at: string | null;
  eta_at?: string | null;
}

export interface Order {
  order_id: string;
  restaurant_id: string;
  restaurant_name: string | null;
  items: CartItem[];
  total: number;
  eta_minutes: number;
  delivery_address: string;
  delivery_city: string;
  status: "PLACED" | "CONFIRMED" | "PREPARING" | "OUT_FOR_DELIVERY" | "DELIVERED" | "CANCELLED";
  elapsed_sim_minutes: number;
  cancellable: boolean;
  high_value_acked: boolean;
  placed_at: string;
  cancelled_at: string | null;
  timeline: OrderTimelineStep[];
}

export interface GateState {
  status: "idle" | "previewed" | "placed";
  confirmation_id: string | null;
  cart_hash: string | null;
  total: number;
  requires_high_value_ack: boolean;
  yes_count: number;
  restaurant_name: string | null;
  eta_minutes: number;
}

export interface ToolTraceEntry {
  id: string;
  name: string;
  callSummary: string;
  resultSummary?: string;
  arguments?: Record<string, unknown>;
  result?: Record<string, unknown>;
  isError?: boolean;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  traces?: ToolTraceEntry[];
  cards?: ChatCard[];
  preview?: OrderPreview;
  orderPlaced?: Order;
  model?: string;
  timestamp: string;
}

export interface MetaInfo {
  cities: string[];
  diets: Diet[];
  canonical_allergens: string[];
  eta_speed_kmh: number;
  high_value_threshold: number;
}

export interface HealthInfo {
  status: string;
  restaurants: number;
  dishes: number;
  sim_speed: number;
  eta_speed_kmh: number;
  driver: string;
}

export interface GeocodedLocation {
  query: string;
  display_name: string;
  city: string;
  lat: number;
  lng: number;
  source: string;
  cached?: boolean;
}

export interface NearbyPlace {
  id: string;
  restaurant_id: string | null;
  name: string;
  source: "openstreetmap" | "demo_catalog" | string;
  orderable: boolean;
  label: string;
  has_menu: boolean;
  amenity: string;
  cuisine: string | null;
  address: string | null;
  lat: number;
  lng: number;
  distance_km: number;
  rating: number | null;
  is_open: boolean | null;
  open_hours: string | null;
  estimated_eta_minutes: number | null;
  price_band: number | null;
}

export interface NearbyPlacesResponse {
  center: { lat: number; lng: number; city?: string | null };
  radius_m: number;
  osm_status: string;
  osm_cached: boolean;
  warning: string | null;
  count: number;
  orderable_count: number;
  discover_only_count: number;
  places: NearbyPlace[];
}

export interface MenuDish {
  dish_id: string;
  name: string;
  price: number;
  eta_minutes: number;
  prep_minutes: number;
  distance_km: number;
  spice_level: number;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  allergens: string[];
  rating: number;
  safe_for_user: boolean;
  unsafe_reasons: string[];
}

export interface RestaurantMenuResponse {
  restaurant: {
    restaurant_id: string;
    name: string;
    city: string;
    cuisine: string;
    rating: number;
    open_hours: string;
    is_open: boolean;
    price_band: number;
  };
  dishes: MenuDish[];
}

export interface RecommendationItem {
  dish_id: string;
  dish_name: string;
  restaurant_id: string;
  restaurant_name: string;
  city: string;
  cuisine: string;
  price: number;
  eta_minutes: number;
  distance_km: number;
  spice_level: number;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  allergens: string[];
  rating: number;
  open_hours: string;
  hours_match_now: boolean | null;
  orderable: boolean;
  source: string;
  badge: "popular" | "suggestion";
  order_count: number;
  ordered_by_user_count: number;
  reason: string;
  score: number;
}

export interface RecommendationsResponse {
  meal_period: string;
  local_hour_ist: number;
  city: string;
  popular_threshold: number;
  count: number;
  notice: string | null;
  recommendations: RecommendationItem[];
}

export interface ChatDishCard {
  kind: "dish";
  dish_id: string;
  name: string;
  restaurant_id: string;
  restaurant_name: string;
  price: number;
  eta_minutes: number;
  veg_type: string;
  jain_friendly?: boolean;
  allergens?: string[];
  badge?: "popular" | "suggestion" | null;
  reason?: string | null;
}

export interface ChatPlaceCard {
  kind: "place";
  id: string;
  restaurant_id: string | null;
  name: string;
  label: string;
  orderable: boolean;
  cuisine: string | null;
  distance_km: number;
  rating: number | null;
  open_hours: string | null;
  estimated_eta_minutes: number | null;
}

export type ChatCard = ChatDishCard | ChatPlaceCard;
