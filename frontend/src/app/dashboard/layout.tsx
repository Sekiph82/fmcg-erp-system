import { DashboardShell } from "@/components/DashboardShell";
import { ProtectedRoute } from "@/components/ProtectedRoute";
import { RouteGuard } from "@/components/RouteGuard";
import { ImpersonationBanner } from "@/components/ImpersonationBanner";

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  return (
    <ProtectedRoute>
      <ImpersonationBanner />
      <DashboardShell><RouteGuard>{children}</RouteGuard></DashboardShell>
    </ProtectedRoute>
  );
}
