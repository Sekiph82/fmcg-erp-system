import axios, {
  type AxiosError,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from "axios";

type RouterLike = { push: (path: string) => void };
let _router: RouterLike | null = null;
type RetryableConfig = InternalAxiosRequestConfig & { _authRefreshAttempted?: boolean };

/** Backend origin; API paths are `/api/v1/...` below it. */
export const API_ORIGIN = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const refreshClient = axios.create({
  baseURL: API_ORIGIN,
  withCredentials: true,
  headers: { "Content-Type": "application/json" },
});
let refreshInFlight: Promise<void> | null = null;

export function setAppRouter(router: RouterLike): void {
  _router = router;
}

// M52.S01.T017: the company the user works in. Sent as X-Company-Id on every call (and mirrored in the erp_company cookie for
// plain browser requests such as downloads); the API validates it against the user's company access and answers 403 otherwise.
const COMPANY_KEY = "erp_company";
export function getActiveCompanyId(): string | null {
  try { return typeof window === "undefined" ? null : window.localStorage.getItem(COMPANY_KEY); } catch { return null; }
}
export function setActiveCompanyId(id: string | null): void {
  try {
    if (typeof window === "undefined") return;
    if (id) window.localStorage.setItem(COMPANY_KEY, id); else window.localStorage.removeItem(COMPANY_KEY);
    document.cookie = `${COMPANY_KEY}=${id ?? ""}; path=/; SameSite=Lax${id ? "; max-age=31536000" : "; max-age=0"}`;
  } catch { /* storage blocked: the API falls back to the user's default company */ }
}
// Never sent on the credential endpoints (a stale id must not be able to break sign-in) nor on the list that feeds the switcher.
const NO_COMPANY_HEADER = /\/api\/v1\/(?:auth\/(?:login|logout|refresh|2fa)|companies\/mine)(?:[/?]|$)/;
const withCompany = (config: InternalAxiosRequestConfig) => {
  const id = getActiveCompanyId();
  if (id && !NO_COMPANY_HEADER.test(`${config.baseURL ?? ""}${config.url ?? ""}`)) config.headers.set("X-Company-Id", id);
  return config;
};

export const apiClient = axios.create({
  baseURL: API_ORIGIN,
  headers: { "Content-Type": "application/json" },
  withCredentials: true,
});

/** Same session handling as apiClient, with `/api/v1` as the base path. */
export const apiV1Client = axios.create({
  baseURL: `${API_ORIGIN}/api/v1`,
  headers: { "Content-Type": "application/json" },
  withCredentials: true,
});

// Credential-checking endpoints: a 401 there means "wrong credentials", not "session expired" (2fa/step-up: a wrong code for a sensitive action).
const AUTH_ENDPOINT = /\/api\/v1\/(?:auth\/(?:login|refresh|2fa\/(?:login-verify|step-up|use-recovery-code|resend-otp|required-setup(?:\/verify)?))|ess\/login|portal\/auth\/(?:login|activate)|supplier-portal\/auth\/login)(?:[/?]|$)/;

function refreshSession(): Promise<void> {
  if (!refreshInFlight) {
    refreshInFlight = refreshClient
      .post("/api/v1/auth/refresh")
      .then(() => undefined)
      .finally(() => { refreshInFlight = null; });
  }
  return refreshInFlight;
}

function redirectToLogin(): void {
  // public and external-partner pages (lead forms, help, shared documents, business cards, distributor/supplier portals) have no staff session
  if (typeof window !== "undefined" && /^\/(forms|kb|unsubscribe|consent-confirm|portal|supplier|verify|d|chat|nps|lp|kartvizit|site|book|pay|survey|docs|plan|v|addin|verify-email)(\/|$)/.test(window.location.pathname)) return;
  if (_router) {
    _router.push("/login");
  } else if (typeof window !== "undefined") {
    window.location.href = "/login";
  }
}

/**
 * fetch() for backend calls: resolves `/api/...` paths against the API origin, always sends the
 * session cookie, and retries once after a session refresh on 401.
 */
export async function apiFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const url = input.startsWith("/") ? `${API_ORIGIN}${input}` : input;
  const company = getActiveCompanyId();
  const headers = new Headers(init.headers);
  if (company && !NO_COMPANY_HEADER.test(url)) headers.set("X-Company-Id", company);
  const options: RequestInit = { ...init, headers, credentials: "include" };
  const res = await fetch(url, options);
  if (res.status !== 401 || AUTH_ENDPOINT.test(url)) return res;
  try {
    await refreshSession();
  } catch {
    redirectToLogin();
    return res;
  }
  return fetch(url, options);
}

// File uploads: drop the default JSON content type so the browser sends multipart with its boundary (M40).
const formDataContentType = (config: InternalAxiosRequestConfig) => {
  if (typeof FormData !== "undefined" && config.data instanceof FormData) config.headers.delete("Content-Type");
  return config;
};
apiClient.interceptors.request.use(formDataContentType);
apiV1Client.interceptors.request.use(formDataContentType);
apiClient.interceptors.request.use(withCompany);
apiV1Client.interceptors.request.use(withCompany);

// M51.S01.T008: system messages from the API (exact backend_messages.json matches) are shown in the user's language.
// The localizer is registered by the app providers (keeps this module free of the i18n catalogs for node tests).
let localizeMessage: (message: string) => string = (m) => m;
export function setApiMessageLocalizer(fn: (message: string) => string) { localizeMessage = fn; }
function localizeApiError(error: AxiosError) {
  const data = error.response?.data as { detail?: unknown } | undefined;
  if (!data || typeof data !== "object") return;
  const fields = (data as { fields?: { message?: unknown }[] }).fields;   // 422 validation errors: one message per field
  if (Array.isArray(fields)) for (const f of fields) if (f && typeof f.message === "string") f.message = localizeMessage(f.message);
  const d = data.detail;
  if (typeof d === "string") data.detail = localizeMessage(d);
  else if (d && typeof d === "object" && typeof (d as { message?: unknown }).message === "string") (d as { message: string }).message = localizeMessage((d as { message: string }).message);
}

const handleResponseError = async (error: AxiosError) => {
    // 403 no_company_access: the stored company is not (or no longer) the user's: forget it and reload with the default
    const body = error.response?.data as { code?: string } | undefined;
    if (error.response?.status === 403 && body?.code === "no_company_access" && getActiveCompanyId() && typeof window !== "undefined") {
      setActiveCompanyId(null);
      window.location.reload();
    }
    localizeApiError(error);
    if (error.response?.status === 401) {
      const original = error.config as RetryableConfig | undefined;
      const requestPath = original?.url ?? "";
      // a sensitive action without a fresh second factor (step_up_required) is not an expired session either
      const isLoginOrRefreshRequest = AUTH_ENDPOINT.test(`${original?.baseURL ?? ""}${requestPath}`)
        || (error.response.data as { detail?: { code?: string } } | undefined)?.detail?.code === "step_up_required";

      if (original && !original._authRefreshAttempted && !isLoginOrRefreshRequest) {
        original._authRefreshAttempted = true;
        try {
          await refreshSession();
          return apiClient(original);
        } catch {
          // Continue to the existing signed-out behavior below.
        }
      }

      if (isLoginOrRefreshRequest) return Promise.reject(error);
      redirectToLogin();
    }
    return Promise.reject(error);
};

apiClient.interceptors.response.use((res: AxiosResponse) => res, handleResponseError);
apiV1Client.interceptors.response.use((res: AxiosResponse) => res, handleResponseError);
