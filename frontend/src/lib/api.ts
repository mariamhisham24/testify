/**
 * Testify API client.
 *
 * All requests go to same-origin /api/*, which next.config.ts
 * rewrites to the FastAPI backend. No CORS, no backend URL here.
 *
 * Token storage: the bearer JWT lives in localStorage. Tradeoff,
 * stated plainly: any XSS on this origin could read it. The
 * mitigation path before public launch is an httpOnly cookie set
 * by the backend plus refresh-token rotation (already tracked as
 * pre-launch backend work); until then we keep the token out of
 * URLs/logs, render no unsanitized HTML anywhere in this app, and
 * the token itself is short-lived (24h).
 */

const TOKEN_KEY = "testify_token";
const USER_KEY = "testify_user";

export interface User {
  id: string;
  email: string;
  full_name: string;
  plan: string;
  credits_remaining: number;
  github_handle?: string | null;
  email_verified?: boolean;
}

export interface MessageResponse {
  message: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export type ScanStatus =
  | "queued"
  | "running"
  | "completed"
  | "partial_timeout"
  | "failed";

export interface ScanProgress {
  type?: string;
  stage?: string;
  message?: string;
  percent?: number;
}

/** Where a finding's citation came from. Backend may omit it on
 *  older scans — the UI then infers from the citation text. */
export type CitationSource = "standard" | "your_doc" | "template";

export interface Bug {
  id: string;
  persona: string;
  title: string;
  severity: string;
  category: string;
  verified_2_of_2: boolean;
  viewport: string;
  repro_steps: string[];
  screenshot_path: string | null;
  rag_citation: string | null;
  citation_source?: CitationSource | string | null;
  fix_snippet: string | null;
  created_at: string | null;
}

export interface Coverage {
  blocked_pages?: Array<{ url?: string; reason?: string }>;
  level?: "full" | "limited" | "blocked" | string | null;
  pages_audited?: number | null;
  pages_attempted?: number | null;
  elements_seen?: number | null;
  blocked_reason?: string | null;
  /** Machine reason code, e.g. "entry_gate". UI maps known codes
   *  to plain copy; unknown codes fall back to the generic banner. */
  reason?: string | null;
  verdict?: string | null;
  [key: string]: unknown;
}

/** Defensive coverage reader: fields are optional and may arrive on
 *  the scan payload, the export payload, or both. Returns null when
 *  absent or full — callers only render for limited/blocked. */
export function coverageOf(
  ...sources: Array<{ coverage?: Coverage | string | null } | null | undefined>
): Coverage | null {
  for (const src of sources) {
    const c = src?.coverage;
    if (!c) continue;
    const cov: Coverage = typeof c === "string" ? { level: c } : c;
    if (cov.level === "limited" || cov.level === "blocked") return cov;
    if (cov.level) return null; // explicit full coverage
  }
  return null;
}

/** Per-persona outcome: what ran, where, and why it found
 *  nothing when it found nothing. Absent/empty on older scans. */
export interface ModeCheck {
  key: string;
  status: string;
  label: Record<"ar" | "en", string>;
  reason: Record<"ar" | "en", string>;
}

export interface PersonaOutcome {
  reason_ar?: string | null;
  persona: string;
  ran: boolean;
  status: "findings" | "no_findings" | "skipped" | "error" | string;
  pages?: string[];
  pages_count?: number | null;
  candidate_findings?: number | null;
  verified_findings?: number | null;
  reason?: string | null;
}

export interface RequirementCriterion {
  id: string;
  text: string;
  kind: string;
  status: "pass" | "fail" | "not_tested" | string;
  check?: string | null;
  evidence?: string | null;
  /** Verbatim line from the user's PRD this verdict came from.
   *  `source_quote` is the assumed contract; the aliases are read
   *  defensively so an older payload still shows its quote. */
  source_quote?: string | null;
  quote?: string | null;
  prd_quote?: string | null;
  source?: string | null;
}

export interface RequirementCoverage {
  criteria: RequirementCriterion[];
  counts: { pass: number; fail: number; not_tested: number };
  total: number;
  extraction?: { method?: string; reason?: string };
  extraction_method?: string;
  prd_title?: string | null;
}

export interface Scan {
  id: string;
  target_url: string;
  mode: string;
  status: ScanStatus;
  checks_config?: {
    is_local_demo?: boolean;
    max_pages?: number;
    personas?: string[] | null;
    viewports?: string[] | null;
    load_test?: unknown;
  };
  health_score: number | null;
  clarity_score: number | null;
  breaking_point_vus: number | null;
  p95_latency_ms: number | null;
  error_rate: number | null;
  summary_verdict: string | null;
  credit_refunded?: boolean;
  live?: {
    stage?: string | null;
    persona?: string | null;
    page?: string | null;
    frame?: number | null;
    updated_at?: string | null;
  } | null;
  coverage?: Coverage | string | null;
  mode_checks?: ModeCheck[];
  persona_outcomes?: PersonaOutcome[];
  requirement_coverage?: RequirementCoverage | null;
  triage?: {
    records: Array<{
      finding_title: string; severity: string;
      root_cause_hypothesis: string; user_impact: string;
      fix_guidance: string; confidence: number; method: string;
    }>;
    severity_agreement?: { agree: number; total: number; rate: number | null };
  } | null;
  regression?: {
    previous_scan_id: string | null;
    new: string[]; fixed: string[]; still_broken: string[];
    counts: { new: number; fixed: number; still_broken: number };
  } | null;
  progress: ScanProgress | null;
  created_at: string | null;
  completed_at: string | null;
  bugs?: Bug[];
  discarded?: unknown[];
}

export interface ScanList {
  scans: Scan[];
  total: number;
  limit: number;
  offset: number;
}

/** Rich report shape from GET /api/scans/{id}/export.json. */
export interface ReportFinding {
  title_ar?: string | null;
  category_ar?: string | null;
  id: string | null;
  persona: string;
  title: string;
  severity: string;
  category: string;
  viewport: string;
  page_url: string | null;
  selector: string | null;
  repro_steps: string[];
  evidence: Record<string, unknown>;
  rag_citation: string | null;
  citation_source?: CitationSource | string | null;
  fix_snippet: string | null;
  screenshot_path: string | null;
  annotated_screenshot_path: string | null;
  verified_2_of_2: boolean;
  /** Occurrences behind this issue group (aggregation). */
  instance_count?: number;
  instance_pages?: Array<string | null>;
}

export interface LoadStep {
  vus: number;
  requests?: number;
  errors?: number;
  error_rate?: number;
  p50_ms?: number | null;
  p95_ms?: number | null;
  p99_ms?: number | null;
  throughput_rps?: number | null;
  aborted?: boolean;
  [key: string]: unknown;
}

export interface LoadReport {
  verdict_ar?: string | null;
  verdict: string | null;
  breaking_point_vus: number | null;
  crossed_threshold: boolean | null;
  p95_latency_ms: number | null;
  error_rate: number | null;
  max_vus_tested: number | null;
  steps: LoadStep[];
}

export interface ScanReport {
  triage?: { records: Array<{ finding_title: string; user_impact_ar?: string | null }> } | null;
  internal_test?: boolean;
  scan_id: string | null;
  target_url: string | null;
  mode: string;
  status: string;
  generated_at: string;
  health_score: number | null;
  clarity_score: number | null;
  score_breakdown: Record<string, unknown>;
  summary_verdict: string | null;
  coverage?: Coverage | string | null;
  pages_visited: string[];
  duration_ms: number | null;
  request_count: number | null;
  candidates_found: number | null;
  discarded_count: number | null;
  load: LoadReport | null;
  findings: ReportFinding[];
  mode_checks?: ModeCheck[];
  persona_outcomes?: PersonaOutcome[];
  requirement_coverage?: RequirementCoverage | null;
  counts: {
    /** Verified issue groups; instances = total occurrences. */
    total: number;
    instances?: number;
    functional_groups?: number;
    functional_instances?: number;
    ux_groups?: number;
    ux_instances?: number;
    by_severity: Record<string, number>;
    by_persona: Record<string, number>;
    by_category: Record<string, number>;
  };
  unverified_suggestions: Array<Record<string, unknown>>;
}

export interface Domain {
  id: string;
  hostname: string;
  is_verified: boolean;
  verification_method: string | null;
  verified_at: string | null;
  created_at: string | null;
  has_test_account: boolean;
  test_account_login_url: string | null;
  test_account_saved_at: string | null;
  verification: {
    method: string;
    well_known_url: string;
    file_content: string;
    dns_txt: { name: string; value: string; note: string };
  };
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function getCachedUser(): User | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(USER_KEY);
    return raw ? (JSON.parse(raw) as User) : null;
  } catch {
    return null;
  }
}

export function saveSession(auth: AuthResponse): void {
  window.localStorage.setItem(TOKEN_KEY, auth.access_token);
  window.localStorage.setItem(USER_KEY, JSON.stringify(auth.user));
}

export function saveUser(user: User): void {
  window.localStorage.setItem(USER_KEY, JSON.stringify(user));
}

export function clearSession(): void {
  window.localStorage.removeItem(TOKEN_KEY);
  window.localStorage.removeItem(USER_KEY);
}

function detailMessage(status: number, body: unknown): string {
  if (body && typeof body === "object") {
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) return detail;
    if (Array.isArray(detail)) {
      // FastAPI 422 validation errors: [{loc, msg, type}, ...]
      const msgs = detail
        .map((item) => {
          if (item && typeof item === "object") {
            const msg = (item as { msg?: unknown }).msg;
            const loc = (item as { loc?: unknown }).loc;
            const field = Array.isArray(loc)
              ? String(loc[loc.length - 1] ?? "")
              : "";
            if (typeof msg === "string") {
              return field ? `${field}: ${msg}` : msg;
            }
          }
          return null;
        })
        .filter(Boolean);
      if (msgs.length) return msgs.join(" · ");
    }
  }
  if (status === 401) return "Your session expired. Sign in again.";
  if (status === 404) return "Not found.";
  if (status >= 500) return "The server hit an error. Try again in a moment.";
  return `Request failed (${status}).`;
}

export async function api<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const token = getToken();
  let res: Response;
  try {
    res = await fetch(path, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(init.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError(
      0,
      "Cannot reach Testify. Try again in a moment.",
    );
  }
  const text = await res.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = null;
  }
  if (!res.ok) {
    if (res.status === 401 && token) clearSession();
    throw new ApiError(res.status, detailMessage(res.status, body));
  }
  return body as T;
}

/** Authenticated file download (report.pdf, issues.md, ...). */
export async function downloadFile(
  path: string,
  filename: string,
): Promise<void> {
  const token = getToken();
  let res: Response;
  try {
    res = await fetch(path, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  } catch {
    throw new ApiError(
      0,
      "Cannot reach Testify. Try again in a moment.",
    );
  }
  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      body = null;
    }
    if (res.status === 401 && token) clearSession();
    throw new ApiError(res.status, detailMessage(res.status, body));
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

// --- Endpoint helpers -------------------------------------------------

export const authApi = {
  // Register does not sign you in: it emails a confirmation link.
  // The response is identical whether or not the email already has
  // an account, so it never reveals who signed up.
  register: (payload: {
    email: string;
    full_name: string;
    password: string;
    accepted_terms: boolean;
  }) =>
    api<MessageResponse>("/api/auth/register", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  login: (payload: { email: string; password: string }) =>
    api<AuthResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  confirmEmail: (token: string) =>
    api<MessageResponse>("/api/auth/confirm-email", {
      method: "POST",
      body: JSON.stringify({ token }),
    }),
  resendConfirmation: (email: string) =>
    api<MessageResponse>("/api/auth/resend-confirmation", {
      method: "POST",
      body: JSON.stringify({ email }),
    }),
  forgotPassword: (email: string) =>
    api<MessageResponse>("/api/auth/forgot-password", {
      method: "POST",
      body: JSON.stringify({ email }),
    }),
  resetPassword: (token: string, newPassword: string) =>
    api<MessageResponse>("/api/auth/reset-password", {
      method: "POST",
      body: JSON.stringify({ token, new_password: newPassword }),
    }),
  me: () => api<User>("/api/auth/me"),
};

export interface ScanCreatePayload {
  target_url: string;
  /** Per-website PRD for THIS scan only (paste or .txt/.md upload,
   *  read client-side). Omitted entirely when the user adds none.
   *  Assumed backend contract: accept both fields on scan create,
   *  scope them to this scan/target, and return
   *  `requirement_coverage` (criteria + counts + source_quote per
   *  criterion) on the scan and/or export payload. */
  prd_text?: string;
  prd_title?: string | null;
  mode: "safe_live" | "full_chaos";
  max_pages: number;
  personas?: string[];
  viewports?: string[];
  load_test?: {
    kind: "ramp" | "spike";
    steps: number[];
    step_duration_s: number;
    paths: string[];
  } | null;
}

export const scansApi = {
  create: (payload: ScanCreatePayload) =>
    api<{ id: string; status: string; target_url: string; mode: string }>(
      "/api/scans",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  list: (limit = 20, offset = 0) =>
    api<ScanList>(`/api/scans?limit=${limit}&offset=${offset}`),
  get: (id: string) => api<Scan>(`/api/scans/${encodeURIComponent(id)}`),
  report: (id: string) =>
    api<ScanReport>(`/api/scans/${encodeURIComponent(id)}/export.json`),
};

export const domainsApi = {
  list: () => api<{ domains: Domain[] }>("/api/domains"),
  create: (hostname: string) =>
    api<Domain>("/api/domains", {
      method: "POST",
      body: JSON.stringify({ hostname }),
    }),
  verify: (id: string) =>
    api<{ ok: boolean; is_verified: boolean; hostname: string }>(
      `/api/domains/${encodeURIComponent(id)}/verify`,
      { method: "POST" },
    ),
  saveTestAccount: (
    id: string,
    body: { username: string; password: string; login_url?: string },
  ) =>
    api<Domain>(`/api/domains/${encodeURIComponent(id)}/test-account`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  removeTestAccount: (id: string) =>
    api<Domain>(`/api/domains/${encodeURIComponent(id)}/test-account`, {
      method: "DELETE",
    }),
};

/** Upload response shape is still settling backend-side; every
 *  count field is optional and the UI reads whichever arrives. */
export interface RagUploadResult {
  ok?: boolean;
  chunks_indexed?: number;
  sections_indexed?: number;
  sections?: number;
  chunks?: number;
  indexed?: number;
  count?: number;
  [key: string]: unknown;
}

export const ragApi = {
  /** Index the user's own requirements (namespace "prd") so scan
   *  findings can cite them next to the built-in standards. */
  uploadDoc: (payload: { title: string; source: string; content: string }) =>
    api<RagUploadResult>("/api/rag/upload", {
      method: "POST",
      body: JSON.stringify({ ...payload, namespace: "prd" }),
    }),
};
