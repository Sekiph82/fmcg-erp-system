// M58.S01.T001 attendance gate client: the existing M42 card QR + one fresh GPS fix, scanned by a registered reader.
import { apiV1Client } from "@/lib/api";

const G = "/attendance-gate";
const fx = async <T,>(path: string) => (await apiV1Client.get<T>(path)).data;
const fpost = async <T,>(path: string, body: unknown) => (await apiV1Client.post<T>(path, body)).data;

export interface DaySummary {
  work_date: string; punches: number; first_in: string | null; last_out: string | null; worked_minutes: number;
  break_minutes: number; late_minutes: number; early_minutes: number; overtime_candidate_minutes: number;
  shift: string | null; flags: string[];
}
export interface ReportRow extends Partial<DaySummary> { employee_id: string; employee: string | null; work_date: string; status: string }
export interface Site { id: string; name: string; lat: number; lng: number; radius_m: number; max_accuracy_m: number; timezone: string; is_active: boolean; trusted_networks?: string }
export interface Terminal { id: string; site_id: string; name: string; direction: "IN" | "OUT"; is_active: boolean; last_seen_at: string | null; site?: string | null;
  device_paired?: boolean; device_label?: string | null; device_bound_at?: string | null; pairing_expires_at?: string | null }
export interface Punch { id: string; employee: string; employee_code: string; photo: string | null; direction: "IN" | "OUT"; punched_at: string; work_date: string; site: string; replay: boolean; gps_flags?: string[] }
export interface GateException { id: string; kind: "ADD" | "VOID"; employee_id: string; site_id: string | null; punch_id: string | null; direction: string | null; punched_at: string | null; reason: string; status: string; requested_by: string | null; decided_by: string | null }

export const gateApi = {
  me: () => fx<{ notice: string; days: DaySummary[] }>(`${G}/me`),
  location: (b: { lat: number; lng: number; accuracy_m: number; fix_at: string }) =>
    fpost<{ site: string; expires_at: string; seconds: number }>(`${G}/me/location`, b),
  activeTerminals: () => fx<Terminal[]>(`${G}/terminals/active`),
  scan: (b: { terminal_id: string; code: string; request_id: string; device_key: string }) => fpost<Punch>(`${G}/scan`, b),
  // M58.S01.T002: each reader is bound to one device through HR's one-time pairing code
  pairingCode: (terminalId: string) => fpost<{ code: string; expires_at: string }>(`${G}/terminals/${terminalId}/pairing`, {}),
  unpair: (terminalId: string) => fpost<Terminal>(`${G}/terminals/${terminalId}/unpair`, {}),
  pair: (b: { code: string; device_label: string }) => fpost<{ terminal: Terminal; device_key: string }>(`${G}/terminals/pair`, b),
  sites: () => fx<Site[]>(`${G}/sites`),
  saveSite: (b: Omit<Site, "id">) => fpost<Site>(`${G}/sites`, b),
  terminals: () => fx<Terminal[]>(`${G}/terminals`),
  saveTerminal: (b: { site_id: string; name: string; direction: "IN" | "OUT"; is_active: boolean }, id?: string) =>
    fpost<Terminal>(`${G}/terminals${id ? `?terminal_id=${id}` : ""}`, b),
  report: (start: string, end: string) => fx<ReportRow[]>(`${G}/report?start=${start}&end=${end}`),
  exceptions: (status?: string) => fx<GateException[]>(`${G}/exceptions${status ? `?status=${status}` : ""}`),
  requestException: (b: Record<string, unknown>) => fpost<GateException>(`${G}/exceptions`, b),
  decide: (id: string, d: "approve" | "reject") => fpost<GateException>(`${G}/exceptions/${id}/${d}`, {}),
  punches: (employeeId: string, start: string, end: string) =>
    fx<{ id: string; direction: "IN" | "OUT"; punched_at: string; source: string; voided: boolean }[]>(`${G}/punches?employee_id=${employeeId}&start=${start}&end=${end}`),
  fillTimesheet: (id: string) => fpost<{ lines_added: number }>(`${G}/timesheets/${id}/fill`, {}),
};
