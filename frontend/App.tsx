import { Navigate, Route, Routes } from "react-router-dom";
import DashboardPage from "@/pages/Dashboard";
import DatasetsPage from "@/pages/Datasets";
import DatasetDetailPage from "@/pages/DatasetDetail";
import ModelsPage from "@/pages/Models";
import ModelDetailPage from "@/pages/ModelDetail";
import ModelAssetsPage from "@/pages/ModelAssets";
import RunsPage from "@/pages/Runs";
import NewRunPage from "@/pages/NewRun";
import RunDetailPage from "@/pages/RunDetail";
import ComparePage from "@/pages/Compare";
import GroupDetailPage from "@/pages/GroupDetail";
import SettingsPage from "@/pages/Settings";

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<DashboardPage />} />
      <Route path="/datasets" element={<DatasetsPage />} />
      <Route path="/datasets/:id" element={<DatasetDetailPage />} />
      <Route path="/models" element={<ModelsPage />} />
      <Route path="/models/:id" element={<ModelDetailPage />} />
      <Route path="/model-assets" element={<ModelAssetsPage />} />
      <Route path="/runs" element={<RunsPage />} />
      <Route path="/runs/new" element={<NewRunPage />} />
      <Route path="/runs/:id" element={<RunDetailPage />} />
      <Route path="/groups/:id" element={<GroupDetailPage />} />
      <Route path="/compare" element={<ComparePage />} />
      <Route path="/settings" element={<SettingsPage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
