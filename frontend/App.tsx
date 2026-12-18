import { Suspense, lazy } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "@/src/auth/AuthContext";
import { LoginPage } from "@/src/auth/LoginPage";

const DashboardPage = lazy(() => import("@/pages/Dashboard"));
const DatasetsPage = lazy(() => import("@/pages/Datasets"));
const DatasetDetailPage = lazy(() => import("@/pages/DatasetDetail"));
const ModelsPage = lazy(() => import("@/pages/Models"));
const ModelDetailPage = lazy(() => import("@/pages/ModelDetail"));
const ModelAssetsPage = lazy(() => import("@/pages/ModelAssets"));
const PapersPage = lazy(() => import("@/pages/Papers"));
const PaperDetailPage = lazy(() => import("@/pages/PaperDetail"));
const KnowledgePage = lazy(() => import("@/pages/Knowledge"));
const RunsPage = lazy(() => import("@/pages/Runs"));
const NewRunPage = lazy(() => import("@/pages/NewRun"));
const BenchmarkPage = lazy(() => import("@/pages/Benchmark"));
const RunDetailPage = lazy(() => import("@/pages/RunDetail"));
const ComparePage = lazy(() => import("@/pages/Compare"));
const GroupDetailPage = lazy(() => import("@/pages/GroupDetail"));
const SettingsPage = lazy(() => import("@/pages/Settings"));
const UsersPage = lazy(() => import("@/pages/Users"));
const AuditLogsPage = lazy(() => import("@/pages/AuditLogs"));
const AccountPage = lazy(() => import("@/pages/Account"));
const AgentPage = lazy(() => import("@/pages/Agent"));

function RouteLoadingFallback() {
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex min-h-dvh items-center justify-center gap-2.5 bg-background-full text-body-regular text-text-tertiary"
    >
      <span
        aria-hidden
        className="size-4 animate-spin rounded-full border-2 border-border-button-default border-t-accent-500"
      />
      页面加载中…
    </div>
  );
}

function NewRunGuard() {
  const { canEdit } = useAuth();
  return canEdit ? <NewRunPage /> : <Navigate to="/runs" replace />;
}

export default function App() {
  const { loading, setupRequired, user } = useAuth();
  if (loading) {
    return <div className="flex min-h-dvh items-center justify-center bg-background-full text-body-regular text-text-tertiary">正在读取登录状态…</div>;
  }
  if (setupRequired || !user) return <LoginPage />;
  return (
    <Suspense fallback={<RouteLoadingFallback />}>
      <Routes>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/agent" element={<AgentPage />} />
        <Route path="/datasets" element={<DatasetsPage />} />
        <Route path="/datasets/:id" element={<DatasetDetailPage />} />
        <Route path="/models" element={<ModelsPage />} />
        <Route path="/models/:id" element={<ModelDetailPage />} />
        <Route path="/model-assets" element={<ModelAssetsPage />} />
        <Route path="/papers" element={<PapersPage />} />
        <Route path="/papers/:id" element={<PaperDetailPage />} />
        <Route path="/knowledge" element={<KnowledgePage />} />
        <Route path="/runs" element={<RunsPage />} />
        <Route path="/benchmark" element={<BenchmarkPage />} />
        <Route path="/runs/new" element={<NewRunGuard />} />
        <Route path="/runs/:id" element={<RunDetailPage />} />
        <Route path="/groups/:id" element={<GroupDetailPage />} />
        <Route path="/compare" element={<ComparePage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/users" element={<UsersPage />} />
        <Route path="/audit-logs" element={<AuditLogsPage />} />
        <Route path="/account" element={<AccountPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Suspense>
  );
}
