import { storage } from "@/src/utils/storage";

export const BACKEND = process.env.EXPO_PUBLIC_BACKEND_URL as string;
export const TOKEN_KEY = "auth_token";

let token: string | null = null;
let onUnauthorized: (() => void) | null = null;

export const setToken = (t: string | null) => {
  token = t;
};
export const getToken = () => token;
export const setUnauthorizedHandler = (fn: () => void) => {
  onUnauthorized = fn;
};

export const authHeaders = (): Record<string, string> => (token ? { Authorization: `Bearer ${token}` } : {});

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function api<T = any>(path: string, opts: { method?: string; body?: any } = {}): Promise<T> {
  const res = await fetch(`${BACKEND}/api${path}`, {
    method: opts.method ?? (opts.body ? "POST" : "GET"),
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  return handle<T>(res);
}

export async function handle<T>(res: Response): Promise<T> {
  if (res.status === 401) {
    await storage.secureRemove(TOKEN_KEY);
    token = null;
    onUnauthorized?.();
  }
  if (!res.ok) {
    let msg = "Something went wrong";
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : msg;
    } catch {}
    throw new ApiError(res.status, msg);
  }
  return res.json();
}

export const fileUrl = (path: string) => `${BACKEND}/api/files/${path}?auth=${encodeURIComponent(token ?? "")}`;

export const EQUIPMENT_OPTIONS: { key: string; label: string; icon: string; note?: string }[] = [
  { key: "truck", label: "Pickup Truck / Van", icon: "car-outline", note: "Required for Junk Removal" },
  { key: "trailer", label: "Utility / Dump Trailer", icon: "trail-sign-outline" },
  { key: "snow_blower", label: "Snow Blower", icon: "snow-outline" },
  { key: "snow_shovel", label: "Snow Shovels", icon: "hammer-outline" },
  { key: "plow", label: "Truck Snow Plow", icon: "shield-outline" },
  { key: "lawn_mower", label: "Lawn Mower", icon: "leaf-outline" },
  { key: "trimmer", label: "String Trimmer", icon: "cut-outline" },
  { key: "leaf_blower", label: "Leaf Blower", icon: "flash-outline" },
  { key: "chainsaw", label: "Chainsaw / Hedge Trimmer", icon: "construct-outline" },
  { key: "dolly", label: "Heavy-Duty Dolly", icon: "cube-outline" },
  { key: "pressure_washer", label: "Pressure Washer", icon: "water-outline" },
  { key: "ladder", label: "Extension Ladder", icon: "reorder-four-outline" },
];

export type Role = "customer" | "contractor";
export type User = {
  user_id: string;
  client_uuid?: string | null;
  contractor_uuid?: string | null;
  email: string;
  name: string;
  picture?: string;
  role: Role | null;
  payouts_enabled?: boolean;
  payout_account_connected?: boolean;
  is_owner?: boolean;
  is_insured?: boolean;
  equipment?: string[];
  owns_truck?: boolean;
  contractor_ack?: boolean;
  has_card?: boolean;
  card?: { brand: string; last4: string } | null;
  vetting_status?: "pending" | "approved" | "rejected" | null;
  vetting_rejection_reason?: string | null;
  vetting_phone?: string | null;
  vetting_experience?: string | null;
  rating: number;
  rating_count: number;
  posting_paused?: boolean;
  contractor_paused?: boolean;
  contractor_pause_reason?: string | null;
  admin_review_required?: boolean;
  admin_review_tier?: string | null;
  is_premium?: boolean;
};

export type JobIssue = {
  id: string;
  category: string;
  title: string;
  description: string;
  severity: "low" | "medium" | "high";
  status: "open" | "in_review" | "resolved";
  opened_by_name: string;
  opened_by_role: string;
  created_at: string;
  comments?: { id: string; author_name: string; author_role: string; text: string; at: string }[];
};
export type JobLogEntry = {
  id: string;
  at: string;
  action: string;
  detail: string;
  actor_name: string;
  actor_role: string;
};
export type JobStatus = "open" | "accepted" | "in_progress" | "completed" | "paid" | "cancelled";
export type Job = {
  id: string;
  customer_id: string;
  customer_name: string;
  contractor_id: string | null;
  contractor_name: string | null;
  service: "snow" | "lawn" | "yard" | "junk" | "pressure_wash" | "gutter" | "pet_waste";
  service_label: string;
  sqft: number;
  conditions: string[];
  address: string;
  notes: string;
  scheduled_for: string;
  scheduled_arrival?: string | null;
  hold_status?: string | null;
  cancellation_fee?: number | null;
  contractor_location?: { lat: number; lng: number; at: string } | null;
  client_location?: { lat: number; lng: number; at: string } | null;
  eta_minutes?: number | null;
  eta_distance_km?: number | null;
  eta_distance_mi?: number | null;
  estimate: { lines: { label: string; amount: number }[]; total: number; contractor_share: number; platform_fee: number; loyalty_discount?: number; discount_kind?: string; loyalty?: { pct: number } };
  price: number;
  proposed_price: number | null;
  price_note: string;
  contractor_share: number;
  platform_fee: number;
  before_photo: { path: string; at: string } | null;
  after_photo: { path: string; at: string } | null;
  status: JobStatus;
  payout_status: string | null;
  tip_amount?: number;
  tip_at?: string | null;
  mileage?: { distance: number; unit: "km" | "mi"; distance_km: number; distance_mi: number; source: string; note?: string; recorded_at: string } | null;
  issues?: JobIssue[];
  activity_log?: JobLogEntry[];
  lat: number | null;
  lng: number | null;
  is_demo?: boolean;
  contractor_rating?: number;
  refund_status?: string;
  rating?: { stars: number; comment: string; at: string };
  dispute?: { reason: string; status: "open" | "upheld" | "rejected"; at: string };
  unread?: number;
  contractor_top_month?: string | null;
  repeat?: "weekly" | "snowfall" | null;
  offered_to?: string[];
  rebooked_to?: string;
  preferred_contractor_id?: string | null;
  preferred_contractor_name?: string | null;
  reserved_until?: string | null;
  customer_rating?: number;
  client_rated?: { stars: number; comment: string } | null;
  created_at: string;
  history: { status: string; at: string }[];
};

export const money = (n: number) => `${n < 0 ? "−" : ""}$${Math.abs(n ?? 0).toFixed(2)}`;
