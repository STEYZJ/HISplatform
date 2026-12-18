import type {
  AgentHealth,
  AgentTask,
  AuthStatus,
  PlatformSettingsResponse,
  OrcaStatus,
  OrcaWebClient,
  AuditLog,
  AuthUser,
  ComparisonPayload,
  Dashboard,
  Dataset,
  DatasetVersion,
  GpuDetail,
  KnowledgeGraph,
  LLMBillingOverview,
  LLMConfig,
  LLMConfigTestResult,
  LLMConfigUpdate,
  LLMUsageOverview,
  LLMWorkflowResponse,
  ModelAsset,
  ModelAssetGroup,
  GroupInfo,
  Paper,
  PaperArchiveResult,
  PaperDuplicateReport,
  PaperList,
  PaperMetadata,
  SearchResults,
  TmuxSession,
  ModelInfo,
  RunDeleteResult,
  RunDetail,
  RunSummary,
  Split,
  StorageInfo,
  SystemInfo,
} from "@/types";

const BASE = "/api";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith("/auth/")) {
      window.dispatchEvent(new Event("hsi:unauthorized"));
    }
    let detail = `${response.status} ${response.statusText}`;
    try {
      const payload = await response.json();
      detail = payload.detail || payload.message || detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

function qs(params: Record<string, string | number | boolean | null | undefined>) {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
  });
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const api = {
  dashboard: () => request<Dashboard>("/dashboard"),
  authStatus: () => request<AuthStatus>("/auth/status"),
  authSetup: (payload: { username: string; display_name: string; password: string }) =>
    request<{ user: AuthUser }>("/auth/setup", { method: "POST", body: JSON.stringify(payload) }),
  authLogin: (payload: { username: string; password: string }) =>
    request<{ user: AuthUser }>("/auth/login", { method: "POST", body: JSON.stringify(payload) }),
  authLogout: () => request<{ ok: boolean }>("/auth/logout", { method: "POST" }),
  authMe: () => request<{ user: AuthUser }>("/auth/me"),
  updateMe: (payload: { display_name?: string; current_password?: string; new_password?: string }) =>
    request<{ user: AuthUser }>("/auth/me", { method: "PATCH", body: JSON.stringify(payload) }),
  teamUsers: () => request<{ users: AuthUser[] }>("/auth/team"),
  users: () => request<{ items: AuthUser[] }>("/users"),
  createUser: (payload: { username: string; display_name: string; password: string; role: string }) =>
    request<{ user: AuthUser }>("/users", { method: "POST", body: JSON.stringify(payload) }),
  updateUser: (id: number, payload: Record<string, unknown>) =>
    request<{ user: AuthUser }>(`/users/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  auditLogs: (params: Record<string, string | number | undefined> = {}) =>
    request<{ items: AuditLog[]; total: number }>(`/audit-logs${qs(params)}`),
  system: () => request<SystemInfo>("/system"),
  settings: () => request<PlatformSettingsResponse>("/settings"),
  updateSettings: (payload: Record<string, unknown>) =>
    request<PlatformSettingsResponse>("/settings", { method: "PATCH", body: JSON.stringify(payload) }),
  gpuDetail: (index: number) => request<GpuDetail>(`/gpus/${index}`),
  storage: () => request<StorageInfo>("/storage"),
  trainingSchema: () =>
    request<{ native: any[]; statuses: string[] }>("/meta/training-schema"),

  datasets: () => request<Dataset[]>("/datasets"),
  dataset: (id: number) => request<Dataset>(`/datasets/${id}`),
  datasetVersion: (id: number) => request<DatasetVersion>(`/dataset-versions/${id}`),
  datasetFiles: (versionId: number) => request<any[]>(`/dataset-versions/${versionId}/files`),
  patchDataset: (id: number, payload: Record<string, unknown>) =>
    request<Dataset>(`/datasets/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteDataset: (id: number) => request(`/datasets/${id}`, { method: "DELETE" }),
  ingestDatasets: (sourceRoot?: string) =>
    request<{ results: any[] }>("/datasets/ingest", {
      method: "POST",
      body: JSON.stringify({ source_root: sourceRoot || null, skip_existing: true }),
    }),
  createSplit: (versionId: number, payload: Record<string, unknown>) =>
    request<Split>(`/dataset-versions/${versionId}/splits`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteSplit: (id: number) => request(`/splits/${id}`, { method: "DELETE" }),

  modelAssets: (params: Record<string, string | number | boolean | null | undefined> = {}) =>
    request<{ items: ModelAsset[]; total: number }>(`/model-assets${qs(params)}`),
  modelAssetGroups: (params: Record<string, string | number | boolean | null | undefined> = {}) =>
    request<{ items: ModelAssetGroup[]; total: number }>(`/model-assets/groups${qs(params)}`),
  modelAsset: (id: number) => request<ModelAsset>(`/model-assets/${id}`),
  renameModelAsset: (id: number, name: string) =>
    request<ModelAsset>(`/model-assets/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ name }),
    }),
  deleteModelAsset: (id: number) => request(`/model-assets/${id}`, { method: "DELETE" }),

  models: () => request<ModelInfo[]>("/models"),
  globalSearch: (q: string) => request<SearchResults>(`/search?q=${encodeURIComponent(q)}`),
  tmuxSessions: () => request<{ available: boolean; sessions: TmuxSession[] }>("/system/tmux"),
  model: (id: number) => request<ModelInfo>(`/models/${id}`),
  syncModels: () => request<{ models: ModelInfo[] }>("/models/sync", { method: "POST" }),
  doctorModel: (id: number) =>
    request<{ ok: boolean; status: string; checks: any[] }>(`/models/${id}/doctor`, { method: "POST" }),
  deleteModel: (id: number) => request(`/models/${id}`, { method: "DELETE" }),

  papers: (params: Record<string, string | number | boolean | null | undefined> = {}) =>
    request<PaperList>(`/papers${qs(params)}`),
  knowledgeGraph: () => request<KnowledgeGraph>("/knowledge/graph"),
  paper: (id: number) => request<Paper>(`/papers/${id}`),
  paperDuplicates: () => request<PaperDuplicateReport>("/papers/duplicates"),
  updatePaper: (id: number, payload: Record<string, unknown>) =>
    request<Paper>(`/papers/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deletePaper: (id: number) => request<{ ok: boolean; id: number }>(`/papers/${id}`, { method: "DELETE" }),
  importLocalPapers: () =>
    request<{ imported: number; skipped: number; errors: { file: string; error: string }[]; directory: string }>(
      "/papers/import-local",
      { method: "POST" },
    ),

  runs: (params: Record<string, string | number | boolean | null | undefined> = {}) =>
    request<{ items: RunSummary[]; total: number }>(`/runs${qs(params)}`),
  run: (id: number) => request<RunDetail>(`/runs/${id}`),
  createRuns: (payload: Record<string, unknown>) =>
    request<{ runs: RunSummary[]; group: { id: number; name: string } | null; split: Split }>("/runs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  cancelRun: (id: number) => request<{ ok: boolean; status: string }>(`/runs/${id}/cancel`, { method: "POST" }),
  retryRun: (id: number) => request<RunSummary>(`/runs/${id}/retry`, { method: "POST" }),
  deleteRun: (id: number) => request(`/runs/${id}`, { method: "DELETE" }),
  deleteRuns: (ids: number[]) =>
    request<RunDeleteResult>("/runs/batch-delete", {
      method: "POST",
      body: JSON.stringify({ ids }),
    }),
  runLogs: (id: number, tail = 40000) =>
    request<{ run_id: number; text: string; status: string }>(`/runs/${id}/logs?tail=${tail}`),
  runMetrics: (id: number) =>
    request<{ run_id: number; series: Record<string, any[]> }>(`/runs/${id}/metrics`),
  inference: (id: number, payload: Record<string, unknown>) =>
    request<RunSummary>(`/runs/${id}/inference`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  groups: () => request<GroupInfo[]>("/groups"),
  group: (id: number) => request<GroupInfo>(`/groups/${id}`),

  comparisons: () => request<any[]>("/comparisons"),
  previewComparison: (payload: Record<string, unknown>) =>
    request<ComparisonPayload>("/comparisons/preview", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  saveComparison: (payload: Record<string, unknown>) =>
    request<any>("/comparisons", { method: "POST", body: JSON.stringify(payload) }),
  comparison: (id: number) => request<ComparisonPayload>(`/comparisons/${id}`),
  deleteComparison: (id: number) => request(`/comparisons/${id}`, { method: "DELETE" }),
  comparisonExportUrl: (id: number, format: string) => `${BASE}/comparisons/${id}/export?format=${format}`,

  agentTasks: () => request<{ items: AgentTask[] }>("/agent/tasks"),
  agentHealth: () => request<AgentHealth>("/agent/health"),
  orcaStatus: () => request<OrcaStatus>("/agent/orca/status"),
  orcaWeb: (address?: string) =>
    request<OrcaWebClient>(`/agent/orca/web${address ? `?address=${encodeURIComponent(address)}` : ""}`, {
      cache: "no-store",
    }),
  orcaSetup: () =>
    request<{ ok: boolean; orca: OrcaStatus; already_registered?: boolean }>("/agent/orca/setup", {
      method: "POST",
    }),
  orcaStart: () =>
    request<{ ok: boolean; lifecycle: Record<string, any> }>("/agent/orca/start", { method: "POST" }),
  orcaStop: () =>
    request<{ ok: boolean; lifecycle: Record<string, any> }>("/agent/orca/stop", { method: "POST" }),
  retryAgentTask: (id: number) =>
    request<{ ok: boolean }>(`/agent/tasks/${id}/retry`, { method: "POST" }),
  adaptLiterature: (payload: { all_missing: boolean; limit: number; online: boolean }) =>
    request<Record<string, any>>("/agent/adapt/literature", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  adaptPaper: (paperId: number, online = true) =>
    request<Record<string, any>>(`/agent/adapt/paper/${paperId}?online=${online}`, { method: "POST" }),
  adaptDataset: (payload: {
    target_id: number;
    model_id?: number | null;
    alias?: string;
    online?: boolean;
  }) =>
    request<Record<string, any>>("/agent/adapt/dataset", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  adaptModel: (payload: { target_id: number }) =>
    request<Record<string, any>>("/agent/adapt/model", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  agentLlmConfig: () => request<LLMConfig>("/agent/llm/config"),
  updateAgentLlmConfig: (payload: LLMConfigUpdate) =>
    request<LLMConfig>("/agent/llm/config", { method: "PUT", body: JSON.stringify(payload) }),
  deleteAgentLlmConfig: () => request<{ ok: boolean }>("/agent/llm/config", { method: "DELETE" }),
  testAgentLlmConfig: () =>
    request<LLMConfigTestResult>("/agent/llm/config/test", { method: "POST" }),
  agentLlmUsage: (params: { month?: string; limit?: number; offset?: number } = {}) =>
    request<LLMUsageOverview>(`/agent/llm/usage${qs(params)}`),
  agentLlmBilling: (month?: string) =>
    request<LLMBillingOverview>(`/agent/llm/billing${qs({ month })}`),
  agentPaperWorkflow: (paperId: number, apply = true) =>
    request<LLMWorkflowResponse>(`/agent/workflows/paper/${paperId}${qs({ apply })}`, { method: "POST" }),
  agentDatasetWorkflow: (datasetId: number) =>
    request<LLMWorkflowResponse>(`/agent/workflows/dataset/${datasetId}`, { method: "POST" }),
  agentModelWorkflow: (modelId: number) =>
    request<LLMWorkflowResponse>(`/agent/workflows/model/${modelId}`, { method: "POST" }),
  agentRunWorkflow: (runId: number) =>
    request<LLMWorkflowResponse>(`/agent/workflows/run/${runId}`, { method: "POST" }),

};

export type RunEventHandler = {
  onStatus?: (payload: { status: string; summary?: Record<string, any> }) => void;
  onLog?: (line: string) => void;
  onDone?: (payload: { status: string }) => void;
  onError?: (error: Event) => void;
};

export function subscribeRunEvents(runId: number, handlers: RunEventHandler): () => void {
  const source = new EventSource(`${BASE}/runs/${runId}/events`);
  source.addEventListener("status", (event) => {
    try {
      handlers.onStatus?.(JSON.parse((event as MessageEvent).data));
    } catch {
      // ignore
    }
  });
  source.addEventListener("log", (event) => {
    try {
      const payload = JSON.parse((event as MessageEvent).data);
      handlers.onLog?.(payload.line);
    } catch {
      // ignore
    }
  });
  source.addEventListener("done", (event) => {
    try {
      handlers.onDone?.(JSON.parse((event as MessageEvent).data));
    } catch {
      // ignore
    }
    source.close();
  });
  source.addEventListener("error", (event) => {
    handlers.onError?.(event);
  });
  return () => source.close();
}

/** Keep in sync with MAX_UPLOAD_BYTES in backend/hsi_platform/services/upload_limits.py. */
export const MAX_UPLOAD_BYTES = 5 * 1024 * 1024 * 1024;
export const UPLOAD_LIMIT_LABEL = `${MAX_UPLOAD_BYTES / 1024 ** 3} GB`;

export function uploadDataset(
  name: string,
  slug: string,
  files: File[],
  onProgress?: (percent: number) => void,
): Promise<Dataset> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append("name", name);
    if (slug) form.append("slug", slug);
    files.forEach((file) => form.append("files", file, file.name));
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${BASE}/datasets/upload`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(Math.round((event.loaded / event.total) * 100));
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as Dataset);
        } catch {
          reject(new Error("Invalid response"));
        }
      } else {
        try {
          const payload = JSON.parse(xhr.responseText);
          reject(new Error(payload.detail || xhr.statusText));
        } catch {
          reject(new Error(xhr.statusText));
        }
      }
    };
    xhr.onerror = () => reject(new Error("Upload failed"));
    xhr.send(form);
  });
}


function postFormWithProgress<T>(
  path: string,
  form: FormData,
  onProgress?: (percent: number) => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${BASE}${path}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(Math.round((event.loaded / event.total) * 100));
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as T);
        } catch {
          reject(new Error("Invalid response"));
        }
      } else {
        try {
          const detail = JSON.parse(xhr.responseText);
          reject(new Error(detail.detail || xhr.statusText));
        } catch {
          reject(new Error(xhr.statusText));
        }
      }
    };
    xhr.onerror = () => reject(new Error("Upload failed"));
    xhr.send(form);
  });
}

export async function inspectPaper(file: File): Promise<PaperMetadata> {
  const form = new FormData();
  form.append("file", file, file.name);
  const response = await fetch(`${BASE}/papers/inspect`, { method: "POST", body: form });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const payload = await response.json();
      detail = payload.detail || detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return (await response.json()) as PaperMetadata;
}

export function uploadPaper(
  payload: {
    file: File;
    title?: string;
    authors?: string;
    venue?: string;
    year?: string;
    doi?: string;
    url?: string;
    tags?: string;
    status?: string;
    notes?: string;
    abstract?: string;
  },
  onProgress?: (percent: number) => void,
): Promise<Paper & { autopilot?: string; task_id?: number | null }> {
  const form = new FormData();
  form.append("file", payload.file, payload.file.name);
  Object.entries(payload).forEach(([key, value]) => {
    if (key === "file" || value === undefined || value === null || value === "") return;
    form.append(key, String(value));
  });
  return postFormWithProgress<Paper & { autopilot?: string; task_id?: number | null }>("/papers/upload", form, onProgress);
}

export function uploadPaperArchive(
  payload: { file: File; status?: string; tags?: string },
  onProgress?: (percent: number) => void,
): Promise<PaperArchiveResult & { autopilot?: string; task_id?: number | null }> {
  const form = new FormData();
  form.append("file", payload.file, payload.file.name);
  if (payload.status) form.append("status", payload.status);
  if (payload.tags) form.append("tags", payload.tags);
  return postFormWithProgress<PaperArchiveResult & { autopilot?: string; task_id?: number | null }>("/papers/upload-archive", form, onProgress);
}


export function uploadModelPackage(
  file: File,
  onProgress?: (percent: number) => void,
): Promise<ModelInfo & { autopilot?: string; task_id?: number | null }> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append("file", file, file.name);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${BASE}/models/import-package`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(Math.round((event.loaded / event.total) * 100));
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as ModelInfo);
        } catch {
          reject(new Error("Invalid response"));
        }
      } else {
        try {
          const payload = JSON.parse(xhr.responseText);
          reject(new Error(payload.detail || xhr.statusText));
        } catch {
          reject(new Error(xhr.statusText));
        }
      }
    };
    xhr.onerror = () => reject(new Error("Upload failed"));
    xhr.send(form);
  });
}

export { toast } from "@/components/base/toast/toast";
