import { apiConfig } from "./api-config";
import { clearRejectedToken, getToken } from "./storage";

export type Credentials = { email: string; password: string };
export type Account = {
  public_slug: string | null;
  is_status_public: boolean;
  id: string;
  email: string;
  created_at: string;
};
export type AccessToken = { access_token: string; token_type: "bearer"; expires_in: number };

export type Contract = { nullable?: boolean } & (
  | { type: "object"; properties: Record<string, Contract>; required?: string[] }
  | { type: "array"; items: Contract }
  | { type: "string" | "integer" | "number" | "boolean" }
);

export type CreateEndpoint = {
  name: string;
  url: string;
  expected_status: number;
  body_contract?: Contract | null;
  strict_mode?: boolean;
  interval_seconds?: number;
  enabled?: boolean;
};

export type Endpoint = Omit<Required<CreateEndpoint>, "body_contract"> & {
  body_contract: Record<string, unknown> | null;
  id: string;
  user_id: string;
  next_due_at: string | null;
  created_at: string;
  updated_at: string;
};

export type DriftIssue = {
  code: string;
  path: string;
  expected: string | number | null;
  actual: string | number | null;
};

export type CheckRun = {
  id: string;
  endpoint_id: string;
  trigger: "manual" | "scheduled";
  started_at: string;
  finished_at: string;
  duration_ms: number;
  expected_status: number;
  observed_status: number | null;
  outcome: "passed" | "contract_failed" | "probe_error";
  differences: DriftIssue[];
  diff_truncated: boolean;
  error_code: string | null;
};

export type IncidentStatus = "open" | "resolved";
export type Incident = {
  severity: "P1" | "P2" | "P3" | null;
  triage_provider: "gemini" | "groq" | "deterministic" | null;
  ai_summary: string | null;
  client_impact: string | null;
  repro_curl: string | null;
  repro_pytest: string | null;
  codex_repair_prompt: string | null;
  id: string;
  endpoint_id: string;
  status: IncidentStatus;
  opened_by_check_run_id: string;
  last_failed_check_run_id: string;
  resolved_by_check_run_id: string | null;
  opened_at: string;
  resolved_at: string | null;
  resolution_reason: "recovered" | "endpoint_archived" | "manual" | null;
};

export type CronRunSummary = {
  checked: number;
  passed: number;
  failed: number;
  incidents_opened: number;
  incidents_resolved: number;
  completed_count: number;
};

export type Page<T> = { items: T[]; next_cursor: string | null };
type PageQuery = { limit?: number; cursor?: string | null };
type IncidentQuery = PageQuery & { endpoint_id?: string; status?: IncidentStatus };

type RequestOptions = {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
  auth?: boolean;
  signal?: AbortSignal;
  headers?: Record<string, string>;
  timeoutMs?: number;
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function errorMessage(payload: unknown, status: number) {
  const detail = isRecord(payload) ? payload.detail : undefined;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const messages = detail.flatMap((issue: unknown) => {
      if (!isRecord(issue) || typeof issue.msg !== "string") return [];
      const field = Array.isArray(issue.loc) ? issue.loc.slice(1).join(".") : "";
      const message = issue.msg.replace(/^Value error, /, "");
      return [field ? `${field}: ${message}` : message];
    });
    if (messages.length) return messages.join("\n");
  }
  return `The PulseGuard API returned HTTP ${status}.`;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { root, error } = apiConfig;
  if (root === undefined) throw new ApiError(error, 0);
  const { method = "GET", body, auth = true, signal, headers: extraHeaders, timeoutMs = 20_000 } = options;
  const token = auth ? await getToken() : null;
  const headers = new Headers(extraHeaders);
  headers.set("Accept", "application/json");
  if (body !== undefined) headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) abort();
  else signal?.addEventListener("abort", abort, { once: true });
  let timedOut = false;
  const timeout = setTimeout(() => {
    timedOut = true;
    abort();
  }, timeoutMs);

  let response: Response;
  let content: string;
  try {
    response = await fetch(`${root}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
      redirect: "error",
      cache: "no-store",
    });
    if (response.status === 401 && token) {
      clearRejectedToken(token);
      abort();
      throw new ApiError("Your session expired. Sign in again.", 401);
    }
    content = await response.text();
  } catch (cause) {
    if (signal?.aborted || cause instanceof ApiError) throw cause;
    if (timedOut) throw new ApiError("The PulseGuard API took too long to respond.", 0);
    const crossOrigin =
      typeof window !== "undefined" &&
      window.location?.origin &&
      new URL(root).origin !== window.location.origin;
    const help = crossOrigin
      ? " Check that the API allows this browser origin in CORS_ORIGINS."
      : " Check the connection and API URL.";
    throw new ApiError(`Could not reach the PulseGuard API.${help}`, 0);
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener("abort", abort);
  }

  let payload: unknown;
  try {
    payload = content ? JSON.parse(content) : undefined;
  } catch {
    if (response.ok)
      throw new ApiError("The PulseGuard API returned an invalid JSON response.", response.status);
  }
  if (!response.ok) {
    const retry = response.headers.get("Retry-After");
    const delay =
      response.status === 429 && retry && /^\d+$/.test(retry) ? ` Try again in ${retry} seconds.` : "";
    throw new ApiError(errorMessage(payload, response.status) + delay, response.status);
  }
  if (payload === undefined && response.status !== 204)
    throw new ApiError("The PulseGuard API returned an empty response.", response.status);
  return payload as T;
}

async function authenticate(path: string, body?: Credentials): Promise<AccessToken> {
  const response = await request<unknown>(path, { method: "POST", body, auth: body === undefined });
  if (
    !isRecord(response) ||
    typeof response.access_token !== "string" ||
    !response.access_token ||
    response.token_type !== "bearer" ||
    typeof response.expires_in !== "number" ||
    !Number.isInteger(response.expires_in) ||
    response.expires_in <= 0 ||
    response.expires_in > 86400
  ) {
    throw new ApiError("The PulseGuard API returned invalid sign-in information.", 200);
  }
  return {
    access_token: response.access_token,
    expires_in: response.expires_in,
    token_type: response.token_type,
  };
}

function withQuery(path: string, values: Record<string, string | number | null | undefined>) {
  const query = Object.entries(values)
    .filter(([, value]) => value !== undefined && value !== null)
    .map(([name, value]) => `${encodeURIComponent(name)}=${encodeURIComponent(String(value))}`)
    .join("&");
  return query ? `${path}?${query}` : path;
}

const endpointPath = (id: string) => `/endpoints/${encodeURIComponent(id)}`;
const incidentPath = (id: string) => `/incidents/${encodeURIComponent(id)}`;

type IncidentDetails = Incident & { endpoint_url: string };
type Probe = CheckRun & { incident_transition: "opened" | "resolved" | null };
export type ChaosMode = "healthy" | "schema_drift" | "latency_spike" | "outage_502";
export type ChannelType = "discord" | "slack" | "telegram" | "expo_push" | "webhook";
export type Channel = {
  id: string;
  name: string;
  channel_type: ChannelType;
  is_active: boolean;
  created_at: string;
};
type ChannelInput = Pick<Channel, "name" | "channel_type"> & {
  target_url_or_token: string;
  telegram_chat_id?: string | null;
  is_active?: boolean;
};
type Delivery = {
  id: string;
  channel_id: string;
  incident_id: string | null;
  event_type: "test" | "incident_opened" | "incident_resolved";
  status: "sent" | "failed";
  http_status: number | null;
  latency_ms: number;
  error_message:
    | "blocked_destination"
    | "dns_failed"
    | "invalid_expo_token"
    | "invalid_telegram_token"
    | "http_error"
    | "provider_rejected"
    | "timeout"
    | "network_error"
    | "invalid_provider_response"
    | "delivery_error"
    | null;
  created_at: string;
};
type Health = "unknown" | "operational" | "degraded";
type PublicStatus = {
  slug: string;
  overall_status: Health;
  uptime_percentage: number | null;
  endpoints: {
    name: string;
    status: Health;
    uptime_percentage: number | null;
    latency_bars: { checked_at: string; latency_ms: number; passed: boolean }[];
  }[];
};
export const api = {
  chaosConfig: (signal: AbortSignal) => request<{ checkout_url: string }>("/chaos/config", { signal }),
  chaos: (mode: ChaosMode) => request<{ mode: ChaosMode }>("/chaos/mode", { method: "POST", body: { mode } }),
  publicStatus: (slug: string, signal: AbortSignal) =>
    request<PublicStatus>("/public/status/" + encodeURIComponent(slug), { auth: false, signal }),
  channels: {
    list: (cursor: string | null, signal?: AbortSignal) =>
      request<Page<Channel>>(withQuery("/alerts/channels", { cursor }), { signal }),
    create: (body: ChannelInput) => request<Channel>("/alerts/channels", { method: "POST", body }),
    remove: (id: string) => request<void>("/alerts/channels/" + id, { method: "DELETE" }),
    test: (id: string) => request<Delivery>("/alerts/channels/" + id + "/test", { method: "POST" }),
  },
  auth: {
    settings: (body: { public_slug: string; is_status_public: boolean }) =>
      request<Account>("/auth/me", { method: "PATCH", body }),
    register: (body: Credentials) =>
      request<Account>("/auth/register", { method: "POST", body, auth: false }),
    login: (body: Credentials) => authenticate("/auth/login", body),
    me: (signal?: AbortSignal) => request<Account>("/auth/me", { signal }),
    demo: () => authenticate("/auth/demo"),
  },
  endpoints: {
    infer: (url: string) =>
      request<{ expected_status: number; body_contract: Contract | null; latency_ms: number }>(
        "/endpoints/infer-contract",
        { method: "POST", body: { url } },
      ),
    list: (query: PageQuery = {}, signal?: AbortSignal) =>
      request<Page<Endpoint>>(withQuery("/endpoints", query), { signal }),
    create: (body: CreateEndpoint) => request<Endpoint>("/endpoints", { method: "POST", body }),
    get: (id: string, signal?: AbortSignal) => request<Endpoint>(endpointPath(id), { signal }),
    update: (id: string, body: Partial<CreateEndpoint>) =>
      request<Endpoint>(endpointPath(id), { method: "PATCH", body }),
    remove: (id: string) => request<void>(endpointPath(id), { method: "DELETE" }),
    check: (id: string) => request<Probe>(`${endpointPath(id)}/check`, { method: "POST" }),
    checks: (id: string, query: PageQuery = {}, signal?: AbortSignal) =>
      request<Page<CheckRun>>(withQuery(`${endpointPath(id)}/checks`, query), { signal }),
  },
  checks: {
    run: (endpointId: string) =>
      request<CheckRun>("/checks/run", { method: "POST", body: { endpoint_id: endpointId } }),
    list: (endpointId: string, query: PageQuery = {}, signal?: AbortSignal) =>
      request<Page<CheckRun>>(withQuery("/checks", { endpoint_id: endpointId, ...query }), { signal }),
    get: (id: string, signal?: AbortSignal) =>
      request<CheckRun>(`/checks/${encodeURIComponent(id)}`, { signal }),
  },
  incidents: {
    diagnose: (id: string) =>
      request<IncidentDetails>(incidentPath(id) + "/diagnose", { method: "POST", timeoutMs: 60000 }),
    issue: (id: string) =>
      request<{ title: string; body: string; url: string }>(incidentPath(id) + "/export/github-issue"),
    deliveries: (id: string, cursor: string | null, signal: AbortSignal) =>
      request<Page<Delivery>>(withQuery(incidentPath(id) + "/deliveries", { cursor }), { signal }),
    list: (query: IncidentQuery = {}, signal?: AbortSignal) =>
      request<Page<IncidentDetails>>(withQuery("/incidents", query), { signal }),
    get: (id: string, signal?: AbortSignal) => request<IncidentDetails>(incidentPath(id), { signal }),
    resolve: (id: string) => request<Incident>(`${incidentPath(id)}/resolve`, { method: "POST" }),
  },
  cron: {
    runDue: (secret: string) =>
      request<CronRunSummary>("/cron/run-due", {
        method: "POST",
        auth: false,
        timeoutMs: 120_000,
        headers: { "X-Cron-Secret": secret },
      }),
  },
};
