import { Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "@/src/auth/AuthContext";
import { LoginPage } from "@/src/auth/LoginPage";
import DashboardPage from "@/pages/Dashboard";
import DatasetsPage from "@/pages/Datasets";
import DatasetDetailPage from "@/pages/DatasetDetail";
import ModelsPage from "@/pages/Models";
import ModelDetailPage from "@/pages/ModelDetail";
import ModelAssetsPage from "@/pages/ModelAssets";
import PapersPage from "@/pages/Papers";
import PaperDetailPage from "@/pages/PaperDetail";
import KnowledgePage from "@/pages/Knowledge";
import RunsPage from "@/pages/Runs";
import NewRunPage from "@/pages/NewRun";
import RunDetailPage from "@/pages/RunDetail";
import ComparePage from "@/pages/Compare";
import GroupDetailPage from "@/pages/GroupDetail";
import SettingsPage from "@/pages/Settings";
import UsersPage from "@/pages/Users";
import AuditLogsPage from "@/pages/AuditLogs";
import AccountPage from "@/pages/Account";
import AgentPage from "@/pages/Agent";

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
  );
}
