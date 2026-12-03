import { Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import ComparePage from "./pages/ComparePage";
import DashboardPage from "./pages/DashboardPage";
import DatasetDetailPage from "./pages/DatasetDetailPage";
import DatasetsPage from "./pages/DatasetsPage";
import GroupDetailPage from "./pages/GroupDetailPage";
import ModelDetailPage from "./pages/ModelDetailPage";
import ModelsPage from "./pages/ModelsPage";
import ModelAssetsPage from "./pages/ModelAssetsPage";
import NewRunPage from "./pages/NewRunPage";
import RunDetailPage from "./pages/RunDetailPage";
import RunsPage from "./pages/RunsPage";
import SettingsPage from "./pages/SettingsPage";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<DashboardPage />} />
        <Route path="datasets" element={<DatasetsPage />} />
        <Route path="datasets/:id" element={<DatasetDetailPage />} />
        <Route path="models" element={<ModelsPage />} />
        <Route path="models/:id" element={<ModelDetailPage />} />
        <Route path="model-assets" element={<ModelAssetsPage />} />
        <Route path="runs" element={<RunsPage />} />
        <Route path="runs/new" element={<NewRunPage />} />
        <Route path="runs/:id" element={<RunDetailPage />} />
        <Route path="groups/:id" element={<GroupDetailPage />} />
        <Route path="compare" element={<ComparePage />} />
        <Route path="compare/:id" element={<ComparePage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
