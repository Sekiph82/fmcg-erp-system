"use client";

import dynamic from "next/dynamic";
import { ModuleWorkspace } from "@/components/workspace";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { integrationsApi, IntegrationCapability, ProviderStatus } from "@/lib/integrations";
import { tx, lx } from "@/lib/i18n/core";

const PROVIDER_META: Record<string, { icon: string; label: string; href: string }> = lx(() => ({
  MPESA: { icon: "📱", label: tx("M-Pesa Daraja"), href: "/dashboard/integrations/mpesa" },
  SHOPIFY: { icon: "🛒", label: tx("Shopify"), href: "/dashboard/integrations/sync" },
  WOOCOMMERCE: { icon: "🛍️", label: tx("WooCommerce"), href: "/dashboard/integrations/sync" },
  BARCODE: { icon: "📷", label: tx("Barcode"), href: "/dashboard/integrations/barcode" },
  IOT: { icon: "🏭", label: tx("IoT / Machines"), href: "/dashboard/integrations/sync" },
  GENERIC: { icon: "🔌", label: tx("Generic"), href: "/dashboard/integrations/logs" },
}));

function StatusBadge({ status }: { status: string }) {
  const cfg: Record<string, string> = {
    ACTIVE: "bg-emerald-100 text-emerald-800",
    INACTIVE: "bg-gray-100 text-gray-600",
    ERROR: "bg-red-100 text-red-800",
    TESTING: "bg-amber-100 text-amber-800",
  };
  return (
    <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${cfg[status] ?? "bg-gray-100 text-gray-600"}`}>
      {status}
    </span>
  );
}

function CapabilityBadge({ status }: { status: string }) {
  const cfg: Record<string, string> = {
    LIVE_READY: "bg-emerald-100 text-emerald-800",
    SANDBOX_READY: "bg-blue-100 text-blue-800",
    SIMULATED_ONLY: "bg-amber-100 text-amber-800",
    STUB_ONLY: "bg-red-100 text-red-800",
    DISABLED: "bg-gray-100 text-gray-600",
  };
  return (
    <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${cfg[status] ?? "bg-gray-100 text-gray-600"}`}>
      {status.replaceAll("_", " ")}
    </span>
  );
}

function ProviderCard({ p }: { p: ProviderStatus }) {
  const meta = PROVIDER_META[p.provider] ?? { icon: "🔌", label: p.name, href: "/dashboard/integrations/logs" };
  const hasErrors = p.recent_failures > 0;

  return (
    <Link href={meta.href} className="block">
      <div className={`bg-white rounded-xl border p-4 hover:shadow-md transition-shadow ${hasErrors ? "border-red-200" : "border-gray-200"}`}>
        <div className="flex items-start justify-between mb-3">
          <div className="flex items-center gap-2">
            <span className="text-2xl">{meta.icon}</span>
            <div>
              <p className="font-semibold text-gray-900 text-sm">{meta.label}</p>
              <p className="text-xs text-gray-500">{p.provider}</p>
            </div>
          </div>
          <StatusBadge status={p.status} />
        </div>

        <div className="grid grid-cols-2 gap-2 mt-3">
          <div className="text-center bg-gray-50 rounded-lg p-2">
            <p className="text-lg font-bold text-gray-900">{p.recent_success}</p>
            <p className="text-xs text-gray-500">{tx("Success (24h)")}</p>
          </div>
          <div className={`text-center rounded-lg p-2 ${hasErrors ? "bg-red-50" : "bg-gray-50"}`}>
            <p className={`text-lg font-bold ${hasErrors ? "text-red-600" : "text-gray-900"}`}>
              {p.recent_failures}
            </p>
            <p className="text-xs text-gray-500">{tx("Errors (24h)")}</p>
          </div>
        </div>

        {p.last_tested_at && (
          <p className="text-xs text-gray-400 mt-2 text-right">
            {tx("Tested:")} {new Date(p.last_tested_at).toLocaleString()}
          </p>
        )}
      </div>
    </Link>
  );
}

function CapabilityCard({ capability }: { capability: IntegrationCapability }) {
  return (
    <div className="bg-white rounded-xl border border-gray-200 p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="font-semibold text-gray-900 text-sm">{capability.label}</p>
          <p className="text-xs text-gray-500 mt-0.5">{capability.provider}</p>
        </div>
        <CapabilityBadge status={capability.effective_status} />
      </div>
      <p className="text-xs text-gray-600 mt-3 min-h-[2.5rem]">{capability.notes}</p>
      <div className="mt-3 flex flex-wrap gap-2 text-[11px]">
        {capability.sandbox_supported && (
          <span className="px-2 py-1 rounded bg-blue-50 text-blue-700">{tx("Sandbox")}</span>
        )}
        {capability.simulation_supported && (
          <span className="px-2 py-1 rounded bg-amber-50 text-amber-700">{tx("Simulation")}</span>
        )}
        {capability.requires_signature_validation && (
          <span className="px-2 py-1 rounded bg-purple-50 text-purple-700">{tx("Signature required")}</span>
        )}
        {capability.can_execute_in_production ? (
          <span className="px-2 py-1 rounded bg-emerald-50 text-emerald-700">{tx("Production allowed")}</span>
        ) : (
          <span className="px-2 py-1 rounded bg-red-50 text-red-700">
            {capability.production_blocked_reason ?? tx("Production blocked")}
          </span>
        )}
      </div>
      {capability.frontend_route && (
        <Link
          href={capability.frontend_route}
          className="inline-flex mt-3 text-xs font-medium text-indigo-600 hover:text-indigo-700"
        >
          {tx("Open workspace")}
        </Link>
      )}
    </div>
  );
}

function IntegrationsDashboardTab() {
  const { data: providers = [], isLoading, refetch } = useQuery({
    queryKey: ["integration-providers"],
    queryFn: integrationsApi.getProviders,
    refetchInterval: 60_000,
  });
  const { data: capabilities = [], isLoading: capabilitiesLoading } = useQuery({
    queryKey: ["integration-capabilities"],
    queryFn: integrationsApi.getCapabilities,
    refetchInterval: 60_000,
  });

  const totalErrors = providers.reduce((s, p) => s + p.recent_failures, 0);
  const totalCalls = providers.reduce((s, p) => s + p.recent_success, 0);
  const activeCount = providers.filter((p) => p.status === "ACTIVE").length;
  const productionBlockedCount = capabilities.filter((c) => !c.can_execute_in_production).length;

  return (
    <div className="w-full min-w-0 px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">{tx("Integration Hub")}</h1>
          <p className="text-gray-500 text-sm mt-0.5">{tx("All external system connections")}</p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => refetch()}
            className="px-3 py-1.5 text-sm bg-white border border-gray-200 rounded-lg hover:bg-gray-50"
          >
            {tx("↻ Refresh")}
          </button>
          <Link
            href="/dashboard/integrations/logs"
            className="px-3 py-1.5 text-sm bg-indigo-600 text-white rounded-lg hover:bg-indigo-700"
          >
            {tx("View Logs")}
          </Link>
        </div>
      </div>

      {/* Summary bar */}
      {!isLoading && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          {[
            { label: tx("Active Providers"), value: activeCount, color: "text-emerald-600" },
            { label: tx("Calls (24h)"), value: totalCalls, color: "text-blue-600" },
            { label: tx("Errors (24h)"), value: totalErrors, color: totalErrors > 0 ? "text-red-600" : "text-gray-600" },
            { label: tx("Production Blocked"), value: productionBlockedCount, color: productionBlockedCount > 0 ? "text-amber-600" : "text-emerald-600" },
          ].map((s) => (
            <div key={s.label} className="bg-white border border-gray-200 rounded-xl p-4 text-center">
              <p className={`text-3xl font-bold ${s.color}`}>{s.value}</p>
              <p className="text-xs text-gray-500 mt-1">{s.label}</p>
            </div>
          ))}
        </div>
      )}

      <div className="space-y-3" data-testid="integration-capabilities">
        <div>
          <h2 className="text-lg font-semibold text-gray-900">{tx("Provider Capability Status")}</h2>
          <p className="text-sm text-gray-500">
            {tx("Source-owned live/sandbox/simulated/stub classification for production readiness review.")}
          </p>
        </div>
        {capabilitiesLoading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {[...Array(4)].map((_, i) => (
              <div key={i} className="h-36 bg-gray-100 rounded-xl animate-pulse" />
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {capabilities.map((capability) => (
              <CapabilityCard key={capability.provider} capability={capability} />
            ))}
          </div>
        )}
      </div>

      {/* Provider cards */}
      {isLoading ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {[...Array(6)].map((_, i) => (
            <div key={i} className="h-36 bg-gray-100 rounded-xl animate-pulse" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {providers.map((p) => (
            <ProviderCard key={p.provider} p={p} />
          ))}
        </div>
      )}

      {/* Quick links */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        {[
          { href: "/dashboard/integrations/mpesa", icon: "📱", label: tx("M-Pesa Transactions") },
          { href: "/dashboard/integrations/logs", icon: "📋", label: tx("Integration Logs") },
          { href: "/dashboard/integrations/barcode", icon: "📷", label: tx("Barcode Scanner") },
          { href: "/dashboard/integrations/sync", icon: "🔄", label: tx("Sync Status") },
        ].map((link) => (
          <Link
            key={link.href}
            href={link.href}
            className="flex flex-col items-center gap-2 p-4 bg-white border border-gray-200 rounded-xl hover:bg-gray-50 hover:border-indigo-300 transition-colors"
          >
            <span className="text-2xl">{link.icon}</span>
            <span className="text-xs text-gray-700 font-medium text-center">{link.label}</span>
          </Link>
        ))}
      </div>
    </div>
  );
}

const IntegrationConsolePage      = dynamic(() => import("@/app/dashboard/integrations/console/page"),       { ssr: false });
const IntegrationCostsPage         = dynamic(() => import("@/app/dashboard/integrations/costs/page"),         { ssr: false });
const IntegrationsMpesaPage        = dynamic(() => import("@/app/dashboard/integrations/mpesa/page"),         { ssr: false });
const ProviderKeysPage             = dynamic(() => import("@/app/dashboard/integrations/provider-keys/page"), { ssr: false });
const CardPaymentsPage             = dynamic(() => import("@/app/dashboard/integrations/card-payments/page"), { ssr: false });
const IntegrationsSyncPage         = dynamic(() => import("@/app/dashboard/integrations/sync/page"),          { ssr: false });
const IntegrationsMarketplacePage  = dynamic(() => import("@/app/dashboard/integrations/marketplace/page"),   { ssr: false });
const IntegrationsBarcodePage      = dynamic(() => import("@/app/dashboard/integrations/barcode/page"),       { ssr: false });
const IntegrationsLogsPage         = dynamic(() => import("@/app/dashboard/integrations/logs/page"),          { ssr: false });
const WebhooksPage                 = dynamic(() => import("@/app/dashboard/webhooks/page"),                   { ssr: false });
const DeveloperPage                = dynamic(() => import("@/app/dashboard/developer/page"),                  { ssr: false });

export default function IntegrationsDashboardPage() {
  const tabs = [
    { key: "overview",        label: tx("Overview"),        permission: "integrations.view", content: <IntegrationsDashboardTab /> },
    { key: "console",         label: tx("Console"),         permission: "integrations.view", content: <IntegrationConsolePage /> },
    { key: "costs",           label: tx("Costs"),           permission: "integrations.view", content: <IntegrationCostsPage /> },
    { key: "mpesa",           label: tx("M-Pesa"),          permission: "integrations.view&mpesa.view_transactions", content: <IntegrationsMpesaPage /> },
    { key: "sync",            label: tx("Sync"),            permission: "integrations.view", content: <IntegrationsSyncPage /> },
    { key: "marketplace",     label: tx("Marketplace"),     permission: "integrations.view", content: <IntegrationsMarketplacePage /> },
    { key: "barcode",         label: tx("Barcode"),         permission: "integrations.view", content: <IntegrationsBarcodePage /> },
    { key: "logs",            label: tx("Logs"),            permission: "integrations.view", content: <IntegrationsLogsPage /> },
    { key: "card-payments",   label: tx("Card payments"),  permission: "integrations.view&finance.approve", content: <CardPaymentsPage /> },
    { key: "provider-keys",   label: tx("Provider Keys"),   permission: "integrations.provider_keys", exact: true, content: <ProviderKeysPage /> },  // superuser or full-access ("*") only
    { key: "webhooks",        label: tx("Webhooks"),        permission: "self.superuser", content: <WebhooksPage /> },  // API is superuser-only
    { key: "developer",       label: tx("Developer"),       permission: "integrations.view", content: <DeveloperPage /> },
  ];
  return (
    <ModuleWorkspace
      title={tx("Integrations")}
      description={tx("M-Pesa, sync, marketplace, barcode, webhooks, developer tools")}
      permission="integrations.view"
      tabs={tabs}
      defaultTab="overview"
    />
  );
}
