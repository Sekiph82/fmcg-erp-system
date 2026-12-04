import { apiClient, API_ORIGIN } from "./api";

export type TwoFAMethod = "totp" | "sms" | "email";

export interface TwoFASetupResponse {
  method: TwoFAMethod;
  secret_key?: string;
  qr_code_uri?: string;
  qr_code_image?: string;
  session_token?: string;  // SMS/email only — pass to verify2FA
}

export interface TwoFAEnableResponse {
  is_enabled: boolean;
  recovery_codes: string[];
}

export interface TwoFASettingsRead {
  is_enabled: boolean;
  method?: TwoFAMethod;
  has_recovery_codes: boolean;
}

export interface LoginVerifyResponse {
  access_token?: string;
  token_type: string;
}

export interface StepUpResponse {
  authorized: boolean;
  stepup_token?: string;
}

export interface TwoFAStatusReport {
  total_users: number;
  users_with_2fa_enabled: number;
  users_without_2fa: number;
  method_breakdown: Record<string, number>;
  failed_attempts_last_24h: number;
}

export async function getSettings(): Promise<TwoFASettingsRead> {
  const res = await apiClient.get<TwoFASettingsRead>("/api/v1/auth/2fa/settings");
  return res.data;
}

export async function revokeAllSessions(): Promise<{ detail: string; refresh_tokens_revoked: number }> {
  const res = await apiClient.post<{ detail: string; refresh_tokens_revoked: number }>("/api/v1/auth/logout-all");
  return res.data;
}

export async function setup2FA(method: TwoFAMethod, phone_number?: string, email?: string): Promise<TwoFASetupResponse> {
  const res = await apiClient.post<TwoFASetupResponse>("/api/v1/auth/2fa/setup", { method, phone_number, email });
  return res.data;
}

export async function setupRequired2FA(session_token: string): Promise<TwoFASetupResponse> {
  const res = await apiClient.post<TwoFASetupResponse>("/api/v1/auth/2fa/required-setup", { session_token });
  return res.data;
}

export async function verifyRequired2FASetup(session_token: string, code: string): Promise<TwoFAEnableResponse> {
  const res = await apiClient.post<TwoFAEnableResponse>("/api/v1/auth/2fa/required-setup/verify", {
    session_token,
    code,
  });
  return res.data;
}

export async function verify2FA(code: string, session_token?: string): Promise<TwoFAEnableResponse> {
  const res = await apiClient.post<TwoFAEnableResponse>("/api/v1/auth/2fa/verify", { code, session_token });
  return res.data;
}

export async function resendOTP(session_token: string): Promise<{ session_token: string; cooldown_seconds: number }> {
  const res = await apiClient.post<{ session_token: string; cooldown_seconds: number }>(
    "/api/v1/auth/2fa/resend-otp",
    { session_token },
  );
  return res.data;
}

export async function disable2FA(password: string): Promise<void> {
  await apiClient.post("/api/v1/auth/2fa/disable", { password });
}

export async function loginVerify(session_token: string, code: string): Promise<LoginVerifyResponse> {
  const res = await apiClient.post<LoginVerifyResponse>("/api/v1/auth/2fa/login-verify", { session_token, code });
  return res.data;
}

export async function useRecoveryCode(session_token: string, code: string): Promise<LoginVerifyResponse> {
  const res = await apiClient.post<LoginVerifyResponse>("/api/v1/auth/2fa/use-recovery-code", { session_token, code });
  return res.data;
}

export async function regenerateRecoveryCodes(): Promise<{ codes: string[] }> {
  const res = await apiClient.post<{ codes: string[] }>("/api/v1/auth/2fa/recovery-codes/regenerate");
  return res.data;
}

export async function stepUp(code: string, action: string): Promise<StepUpResponse> {
  const res = await apiClient.post<StepUpResponse>("/api/v1/auth/2fa/step-up", { code, action });
  return res.data;
}

export async function get2FAReport(): Promise<TwoFAStatusReport> {
  const res = await apiClient.get<TwoFAStatusReport>("/api/v1/auth/2fa/report");
  return res.data;
}

export async function getSecurityRiskReport() {
  const res = await apiClient.get("/api/v1/auth/2fa/ai/security-risk");
  return res.data;
}

export async function getAccessAnomalyReport() {
  const res = await apiClient.get("/api/v1/auth/2fa/ai/access-anomaly");
  return res.data;
}

// M53.S01.T003: SSO users without an ERP authenticator confirm a sensitive action by signing in again at the company IdP
// (password + second factor). The ERP hands back a short-lived step-up token for that one action in the URL fragment.
export function idpStepUp(action: string, next: string): void {
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- the ERP API origin, a full-page redirect to the IdP
  window.location.href = `${API_ORIGIN}/api/v1/sso/step-up/start?action=${encodeURIComponent(action)}&next=${encodeURIComponent(next)}`;
}

/** The IdP step-up token for `action` from the URL fragment, taken once (the fragment is cleared from the address bar). */
export function takeIdpStepUp(action: string): string | null {
  if (typeof window === "undefined" || !window.location.hash) return null;
  const h = new URLSearchParams(window.location.hash.slice(1));
  if (h.get("stepup_action") !== action || !h.get("stepup")) return null;
  window.history.replaceState(null, "", window.location.pathname + window.location.search);
  return h.get("stepup");
}
