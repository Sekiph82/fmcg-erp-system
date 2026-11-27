import { headers } from "next/headers";

/** Server-side fetches of public site pages forward the visitor's site host, so a multi-company API can tell which company's site it is. */
export async function siteHeaders(): Promise<Record<string, string>> {
  const h = await headers();
  const host = h.get("x-forwarded-host") ?? h.get("host");
  return host ? { "X-Forwarded-Host": host } : {};
}
