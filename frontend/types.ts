export type Status =
  | "queued"
  | "starting"
  | "running"
  | "cancelling"
  | "completed"
  | "failed"
  | "cancelled";

export interface ParamSpec {
  key: string;
  label: string;
  type: "int" | "float" | "bool" | "str" | "select" | string;
  default?: unknown;
  min?: number;
  max?: number;
  step?: number;
  help?: string;
  choices?: string[];
  applies_to?: string;
  cli?: string;
}

export interface Split {
  id: number;
  name: string;
  method: string;
  seed: number;
  config: Record<string, unknown>;
  train_count: number;
  val_count: number;
  test_count: number;
  fingerprint: string;
  file_id: number | null;
  file_url: string | null;
  meta: Record<string, unknown>;
  created_at: string | null;
}

export interface DatasetVersion {
  id: number;
  dataset_id: number;
  version: number;
  shape: number[];
  bands: number;
  classes: number;
  class_names: string[];
  class_counts: Record<string, number>;
  labeled_pixels: number;
  dtype: string;
  status: string;
  meta: Record<string, unknown>;
  preview_rgb_url: string | null;
  preview_gt_url: string | null;
  file_count: number;
  splits: Split[];
  created_at: string | null;
}

export interface Dataset {
  id: number;
  slug: string;
  name: string;
  description: string;
  source: string;
  builtin: boolean;
  default_patch_size: number;
  class_names: string[];
  notes: string;
  literature: ModelLiterature[];
  version_count: number;
  latest_version: DatasetVersion | null;
  versions?: DatasetVersion[];
  created_at: string | null;
  updated_at: string | null;
  deleted_at?: string | null;
}

export type UserRole = "admin" | "researcher" | "viewer";

export interface AuthUser {
  id: number | null;
  username: string;
  display_name: string;
  role: UserRole;
  is_active: boolean;
  /** 是否启用双因素认证；旧后端可能不返回，按未启用处理。 */
  mfa_enabled?: boolean;
  /** 账号邮箱（可选，旧后端可能不返回）。 */
  email?: string;
  created_at?: string | null;
  last_login_at?: string | null;
  run_count?: number;
  dataset_count?: number;
}

export interface ModelLiterature {
  title: string;
  authors?: string;
  venue?: string;
  year?: number;
  doi?: string;
  url?: string;
  pdf_url?: string;
  note?: string;
}

export type PaperStatus = "unread" | "reading" | "read";

export interface PaperOwner {
  id: number;
  username: string;
  display_name: string;
}

export interface Paper {
  id: number;
  title: string;
  authors: string;
  venue: string;
  year: number | null;
  doi: string;
  url: string;
  abstract: string;
  notes: string;
  status: PaperStatus;
  favorite: boolean;
  partition: string;
  tags: string[];
  keywords: string[];
  file_id: number | null;
  file_url: string | null;
  download_url: string | null;
  filename: string;
  size: number;
  owner: PaperOwner | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface PaperMetadata {
  filename: string;
  title: string;
  authors: string;
  venue: string;
  year: number | null;
  doi: string;
  url: string;
}

export interface PaperArchiveResult {
  imported: number;
  skipped: number;
  errors: { file: string; error: string }[];
  papers: Paper[];
}

export type PaperDuplicateKind = "file" | "content" | "doi" | "title";

export interface PaperDuplicateGroup {
  kind: PaperDuplicateKind;
  label: string;
  key: string;
  papers: Paper[];
}

export interface PaperDuplicateReport {
  groups: PaperDuplicateGroup[];
  group_count: number;
  paper_count: number;
}

export type KnowledgeNodeType =
  | "paper"
  | "author"
  | "venue"
  | "tag"
  | "keyword"
  | "year"
  | "partition";

export interface KnowledgeNodeMeta {
  paper_id?: number;
  year?: number | null;
  venue?: string;
  partition?: string;
  status?: string;
  authors?: string;
}

export interface KnowledgeNode {
  id: string;
  type: KnowledgeNodeType;
  label: string;
  weight: number;
  meta: KnowledgeNodeMeta;
  x: number;
  y: number;
}

export interface KnowledgeEdge {
  id: string;
  source: string;
  target: string;
  type: Exclude<KnowledgeNodeType, "paper">;
}

export interface KnowledgeStats {
  papers: number;
  authors: number;
  venues: number;
  tags: number;
  keywords: number;
  years: number;
  partitions: number;
  nodes: number;
  edges: number;
}

export interface KnowledgeGraph {
  nodes: KnowledgeNode[];
  edges: KnowledgeEdge[];
  stats: KnowledgeStats;
  updated_at: string | null;
  cached: boolean;
}

export interface PaperTagFacet {
  name: string;
  count: number;
}

export interface PaperYearFacet {
  year: number;
  count: number;
}

export interface PaperPartitionFacet {
  name: string;
  value: string;
  count: number;
}

export interface PaperStats {
  total: number;
  unread: number;
  reading: number;
  read: number;
  favorite: number;
}

export interface PaperList {
  items: Paper[];
  total: number;
  stats: PaperStats;
  tags: PaperTagFacet[];
  keywords: PaperTagFacet[];
  venues: PaperTagFacet[];
  years: PaperYearFacet[];
  partitions: PaperPartitionFacet[];
}

export interface ModelInfo {
  id: number;
  slug: string;
  name: string;
  family: string;
  base_model: string;
  variant_label: string;
  description: string;
  source_type: "native" | "external";
  code_availability: "source" | "reproduction";
  source_path: string;
  entry: string;
  python_path: string;
  adapter_file: string;
  supported_datasets: string[];
  param_schema: ParamSpec[];
  defaults: Record<string, unknown>;
  capabilities: Record<string, unknown>;
  status: string;
  status_detail: string;
  meta: Record<string, unknown>;
  run_count?: number;
  last_run?: RunSummary | null;
  literature?: ModelLiterature[];
  updated_at: string | null;
  deleted_at?: string | null;
}


export interface SearchResults {
  q: string;
  runs: { id: number; name: string; status: string; model: string | null; dataset: string | null; oa: number | null }[];
  models: { id: number; name: string; slug: string; family: string }[];
  datasets: { id: number; name: string; slug: string }[];
  assets: { id: number; name: string; run_id: number }[];
  papers: { id: number; title: string; authors: string; year: number | null; status: PaperStatus }[];
}

export interface TmuxSession {
  name: string;
  created_at: number | null;
  attached: boolean;
  windows: number;
  run_id: number | null;
  run_name: string | null;
  run_status: string | null;
  owner?: { id: number; username: string; display_name: string } | null;
}

export interface RunSummary {
  id: number;
  name: string;
  kind: "train" | "inference";
  status: Status;
  group_id: number | null;
  parent_run_id: number | null;
  seed: number;
  device: string;
  tmux_session?: string | null;
  owner?: { id: number; username: string; display_name: string; role: UserRole } | null;
  stage: string;
  tags: string[];
  notes: string;
  params: Record<string, unknown>;
  summary: Record<string, any>;
  metrics: Record<string, any>;
  resources?: {
    gpu_index: number | null;
    gpu_memory_peak_mb: number | null;
    gpu_memory_avg_mb: number | null;
    gpu_util_avg: number | null;
    gpu_util_max: number | null;
    cpu_peak_percent: number | null;
    ram_peak_mb: number | null;
    samples: number;
    scope: string;
  } | null;
  best_epoch: number | null;
  split_fingerprint: string;
  error: string;
  duration_sec: number | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  dataset: {
    id: number;
    slug: string;
    name: string;
    version_id: number;
    version: number;
    classes: number;
    class_names: string[];
    shape: number[];
  } | null;
  model: {
    id: number;
    slug: string;
    name: string;
    family: string;
    source_type: string;
    code_availability: string;
    capabilities?: Record<string, unknown>;
  } | null;
  split: Split | null;
}

export interface RunDeleteResult {
  deleted: number[];
  blocked_assets: { run_id: number; asset_id: number; asset_name: string }[];
  blocked_active: number[];
  missing: number[];
}

export interface MetricPoint {
  epoch: number;
  loss: number | null;
  oa: number | null;
  aa: number | null;
  kappa: number | null;
  lr: number | null;
  extra?: Record<string, unknown>;
}

export interface Artifact {
  id: number;
  kind: string;
  name: string;
  file_id: number;
  url: string;
  download_url: string;
  meta: Record<string, unknown>;
}

export interface Checkpoint {
  id: number;
  epoch: number;
  is_best: boolean;
  metrics: Record<string, any>;
  file_id: number;
  url: string;
  download_url: string;
}

export interface RunDetail extends RunSummary {
  metrics_series: Record<string, MetricPoint[]>;
  artifacts: Artifact[];
  checkpoints: Checkpoint[];
  log_url: string | null;
  has_map: boolean;
}

export interface ModelAssetGroup {
  model: { id: number; slug: string; name: string; base_model?: string; family: string };
  base_model: string;
  variants: {
    id: number;
    slug: string;
    name: string;
    variant_label: string;
    source_path: string;
    status: string;
    asset_count: number;
  }[];
  asset_count: number;
  dataset_count: number;
  seed_count: number;
  datasets: { id: number; slug: string; name: string }[];
  best_oa: number | null;
  latest_created_at: string | null;
}

export interface ModelAsset {
  id: number;
  name: string;
  notes: string;
  run_id: number;
  checkpoint_id: number | null;
  created_at: string | null;
  updated_at: string | null;
  model: { id: number; slug: string; name: string; family: string; base_model?: string; variant_label?: string } | null;
  dataset: {
    id: number;
    slug: string;
    name: string;
    version: number;
    version_id: number;
    classes: number;
    class_names: string[];
  } | null;
  run: {
    id: number;
    name: string;
    seed: number;
    status: string;
    stage: string;
    split_fingerprint: string;
    duration_sec: number | null;
    created_at: string | null;
  } | null;
  metrics: Record<string, any>;
  params: Record<string, any>;
  checkpoint: {
    id: number;
    epoch: number;
    file_id: number;
    url: string;
    download_url: string;
  } | null;
  map_url: string | null;
}

export interface GroupAggregate {
  mean: number | null;
  std: number | null;
  min: number | null;
  max: number | null;
  count: number;
}

export interface GroupInfo {
  id: number;
  name: string;
  stage: string;
  notes: string;
  seeds: number[];
  base_params: Record<string, unknown>;
  created_at: string | null;
  aggregate: Record<string, GroupAggregate>;
  model: { id: number; slug: string; name: string } | null;
  dataset: { version_id: number; version: number; dataset_id: number } | null;
  run_count: number;
  runs: RunSummary[];
}

export interface ComparisonSummary {
  id: number;
  name: string;
  run_ids: number[];
  group_ids: number[];
  options: Record<string, unknown>;
  notes: string;
  created_at: string | null;
  runs?: RunDetail[];
}

export interface ComparisonPayload {
  runs: RunDetail[];
  series: Record<string, Record<string, MetricPoint[]>>;
  per_class: {
    classes: { id: number; name: string }[];
    rows: {
      run_id: number;
      label: string;
      status: string;
      values: Record<string, number | null>;
      oa: number | null;
      aa: number | null;
      kappa: number | null;
    }[];
  };
  config_diff: {
    key: string;
    values: Record<string, unknown>;
    different: boolean;
  }[];
  split_fingerprints: string[];
  warnings: string[];
  groups: GroupInfo[];
  summary_table: Record<string, any>[];
  comparison?: ComparisonSummary;
}

export interface GpuInfo {
  index: number;
  name: string;
  memory_total_mb: number;
  memory_used_mb: number;
  utilization: number;
  temperature_c: number;
}

export interface GpuProcess {
  pid: number;
  user: string;
  process_name: string;
  used_memory_mb: number;
  command: string;
  run_id: number | null;
  run_name: string | null;
  run_status: string | null;
}

export interface GpuDetail extends GpuInfo {
  processes: GpuProcess[];
  process_count: number;
}

export type DiskLevel = "ok" | "warning" | "critical";

export interface DiskInfo {
  total: number;
  used: number;
  free: number;
  /** 已使用百分比；旧后端可能不返回，前端按 used/total 回退计算。 */
  percent_used?: number;
  /** 磁盘水位状态；旧后端可能不返回，前端按 ok 处理。 */
  level?: DiskLevel;
  warn_threshold_percent?: number;
  critical_threshold_percent?: number;
}

export interface StorageInfo {
  backend: { backend: string; ready: boolean; detail: string };
  database_bytes: number;
  object_count: number;
  object_bytes: number;
  disk: DiskInfo;
  paths: Record<string, string>;
  /** 后端返回的中文磁盘/存储警告。 */
  warnings?: string[];
}

export interface OidcStatus {
  enabled: boolean;
  provider_name: string;
  login_url: string;
}

export interface AuthStatus {
  setup_required: boolean;
  authenticated: boolean;
  user: AuthUser | null;
  /** 后端返回的密码策略提示（可选，兼容旧后端）。 */
  password_hint?: string | null;
  /** OIDC 单点登录状态（可选，兼容旧后端）。 */
  oidc?: OidcStatus;
}

export interface AuthLoginPayload {
  username: string;
  password: string;
  mfa_code?: string;
  recovery_code?: string;
}

export interface MfaSetupResult {
  secret: string;
  otpauth_url: string;
  issuer: string;
  account: string;
}

export interface MfaEnableResult {
  ok: boolean;
  recovery_codes: string[];
  mfa_enabled: boolean;
}

export interface MfaDisablePayload {
  password: string;
  code?: string;
  recovery_code?: string;
}

export interface MfaDisableResult {
  ok: boolean;
  mfa_enabled: boolean;
}

export interface ApiTokenItem {
  id: number;
  name: string;
  token_prefix: string;
  scopes: string;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  created_at: string | null;
}

export interface ApiTokenCreatePayload {
  name?: string;
  expires_days?: number | null;
  scopes?: string[];
}

export interface ApiTokenCreateResult {
  token: string;
  item: ApiTokenItem;
}

export interface ExternalAgentConfig {
  configured: boolean;
  enabled: boolean;
  provider: string;
  provider_label: string;
  model: string;
  api_style: string;
  gateway: {
    supported: boolean;
    reason: string;
    base_url_path: string;
    models_path: string;
    chat_completions_path: string;
  };
  mcp: {
    endpoint_path: string;
    transport: string;
    stdio_bridge: string;
  };
  required_token_scopes: string[];
}

export interface NotificationSettings {
  webhook_url: string;
  email: string;
  on_success: boolean;
  on_failure: boolean;
}

export interface NotificationSettingsUpdate {
  webhook_url?: string;
  email?: string;
  on_success?: boolean;
  on_failure?: boolean;
}

export interface PixelSpectrum {
  x: number;
  y: number;
  bands: number;
  class_id: number | null;
  values: (number | null)[];
  truncated?: boolean;
}

export interface RunActivity {
  year: number;
  total: number;
  previous_total: number;
  delta_percent: number | null;
  daily: Record<string, number>;
  monthly: { month: number; count: number }[];
  yearly: { year: number; count: number }[];
  active_days: number;
  longest_streak: number;
  peak_day: { date: string; count: number } | null;
}

export interface ActivityUser {
  id: number;
  username: string;
  display_name: string;
  activity: RunActivity;
}

export interface Dashboard {
  counts: {
    datasets: number;
    dataset_versions: number;
    models: number;
    model_assets: number;
    runs: number;
    running: number;
    queued: number;
    completed: number;
    failed: number;
    groups: number;
    comparisons: number;
  };
  activity: RunActivity;
  activity_users: ActivityUser[];
  storage: StorageInfo;
  gpus: GpuInfo[];
  tmux: { available: boolean; sessions: TmuxSession[] };
  recent_runs: RunSummary[];
  running_runs: RunSummary[];
  best_runs: RunSummary[];
}

export interface SystemInfo {
  app: string;
  version: string;
  counts: Dashboard["counts"];
  storage: StorageInfo;
  gpus: GpuInfo[];
  settings: Record<string, unknown>;
}

export interface AuditLog {
  id: number;
  kind: string;
  actor_id: number | null;
  actor_username: string;
  actor_role: string;
  method: string;
  path: string;
  status_code: number | null;
  ip_address: string;
  user_agent: string;
  duration_ms: number | null;
  entity_type: string;
  entity_id: number | null;
  message: string;
  detail: string;
  created_at: string | null;
}

export interface OrcaAgent {
  id: string;
  name: string;
}

export interface OrcaStatus {
  installed: boolean;
  ready: boolean;
  lifecycle?: {
    phase: string;
    owned: boolean;
    managed_by: string;
    pid?: number | null;
    endpoint?: string;
    detail?: string;
  };
  binary: string;
  version: string;
  workspace: string;
  worktree_id: string;
  agents: OrcaAgent[];
  detail: string;
  download?: string;
}

export interface OrcaWebClient {
  url: string;
  proxied?: boolean;
  endpoint: string;
  device_id: string;
  address: string;
  version: string;
  agents: OrcaAgent[];
  workspace: string;
}

export interface AgentTask {
  id: number;
  kind: string;
  target_type: string;
  target_id: number | null;
  title: string;
  status: string;
  attempts?: number;
  input: Record<string, unknown>;
  result: Record<string, unknown>;
  error: string;
  created_at: string | null;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface PlatformSettingDef {
  key: string;
  type: "bool" | "int" | "float" | "number" | "str" | "select" | string;
  default: unknown;
  choices: string[];
  label: string;
  description: string;
  group: string;
}

export interface SplitPreset {
  id: number;
  name: string;
  scope: string;
  method: string;
  dataset_slug: string | null;
  model_id: number | null;
  builtin: boolean;
  seed: number;
  train_ratio: number | null;
  val_ratio: number | null;
  test_ratio: number | null;
  train_count_per_class: number | null;
  val_count_per_class: number | null;
  test_count_per_class: number | null;
  class_counts: { class_id: number; split: string; count: number }[];
}

export interface ModelDoctorCheck {
  name: string;
  ok: boolean;
  detail?: string;
}

export interface ModelDoctorResult {
  ok: boolean;
  status: string;
  checks: ModelDoctorCheck[];
}

export interface PlatformSettingsResponse {
  values: Record<string, unknown>;
  schema: PlatformSettingDef[];
}

export interface AgentHealth {
  score: number;
  overview: Record<string, any>;
  issues: { severity: string; area: string; message: string; action: string; link: string }[];
  recommendations: string[];
}

export interface LLMProviderPrice {
  input: number;
  output: number;
}

export interface LLMProviderPreset {
  id: string;
  label: string;
  api_style: string;
  default_base_url: string;
  default_models: string[];
  currency: string;
  suggested_prices: Record<string, LLMProviderPrice>;
  requires_base_url: boolean;
}

export interface LLMConfig {
  configured: boolean;
  enabled: boolean;
  provider: string;
  provider_label: string;
  base_url: string;
  model: string;
  api_key_masked: string;
  has_api_key: boolean;
  currency: string;
  input_price_per_million: number;
  output_price_per_million: number;
  monthly_budget: number;
  created_at?: string | null;
  updated_at?: string | null;
  providers: LLMProviderPreset[];
}

export interface LLMConfigUpdate {
  provider: string;
  base_url?: string;
  model: string;
  api_key?: string;
  currency?: string;
  input_price_per_million?: number;
  output_price_per_million?: number;
  monthly_budget?: number;
  enabled?: boolean;
}

export interface LLMUsage {
  provider: string;
  model: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  input_cost: number;
  output_cost: number;
  total_cost: number;
  currency: string;
}

export interface LLMConfigTestResult {
  ok: boolean;
  reply: string;
  provider: string;
  model: string;
  usage: LLMUsage;
  latency_ms: number;
}

export interface LLMUsageSummary {
  month_requests: number;
  month_prompt_tokens: number;
  month_completion_tokens: number;
  month_total_tokens: number;
  month_cost: number;
  month_cost_by_currency: Record<string, number>;
  all_requests: number;
  all_total_tokens: number;
  all_cost_by_currency: Record<string, number>;
}

export interface LLMBudgetStatus {
  monthly_budget: number;
  currency: string;
  spent: number;
  remaining: number | null;
  used_percent: number | null;
  exceeded: boolean;
}

export interface LLMUsageItem {
  id: number;
  task_id: number | null;
  operation: string;
  provider: string;
  model: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  input_cost: number;
  output_cost: number;
  total_cost: number;
  currency: string;
  status: string;
  error: string;
  created_at: string | null;
}

export interface LLMUsageOverview {
  month: string;
  currency: string;
  summary: LLMUsageSummary;
  budget: LLMBudgetStatus;
  items: LLMUsageItem[];
  total: number;
}

export interface LLMBillingUser {
  user_id: number;
  username: string;
  display_name: string;
  role: string;
  configured: boolean;
  provider: string;
  model: string;
  currency: string;
  monthly_budget: number;
  requests: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost: number;
  cost_by_currency: Record<string, number>;
  total_cost_all_time: number;
  budget_used_percent: number | null;
  last_used_at: string | null;
}

export interface LLMBillingTotals {
  requests: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_by_currency: Record<string, number>;
}

export interface LLMBillingOverview {
  month: string;
  users: LLMBillingUser[];
  totals: LLMBillingTotals;
}

export interface LLMWorkflowApplied {
  fields?: string[];
  tags?: string[];
}

export interface LLMWorkflowResponse {
  task: AgentTask;
  result: Record<string, any>;
  applied: LLMWorkflowApplied;
  usage: LLMUsage;
}

export interface AgentChatOperation {
  tool: string;
  summary: string;
  /** Some tool-loop payloads report the tool name as `action`; tolerate both. */
  action?: string;
  step?: number;
  ok?: boolean;
  args?: unknown;
}

export interface AgentChatUsage {
  provider?: string;
  model?: string;
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens?: number;
  input_cost?: number;
  output_cost?: number;
  total_cost?: number;
  currency?: string;
}

export interface AgentChatSession {
  id: string | number;
  title: string;
  provider?: string;
  model?: string;
  created_at?: string | null;
  updated_at?: string | null;
  message_count?: number;
}

export interface AgentChatMessage {
  id: string | number;
  role: "user" | "assistant";
  content: string;
  operations?: AgentChatOperation[];
  usage?: AgentChatUsage | null;
  created_at?: string | null;
}

export interface AgentChatMessageList {
  session: AgentChatSession;
  items: AgentChatMessage[];
}

export interface AgentChatSendResponse {
  session: AgentChatSession;
  user_message: AgentChatMessage;
  reply: AgentChatMessage;
  usage?: AgentChatUsage;
}

export type BenchmarkMetric = "oa" | "aa" | "kappa";

export type BenchmarkQueryValue = string | number | boolean | null | undefined;

export type BenchmarkQueryParams = Record<string, BenchmarkQueryValue>;

export interface BenchmarkDataset {
  id: number;
  slug: string;
  name: string;
}

export interface BenchmarkModel {
  id: number;
  slug: string;
  name: string;
  base_model?: string;
  family: string;
  source_type: "native" | "external" | string;
  variant_label?: string;
  code_availability?: string;
}

export interface BenchmarkCell {
  model_id: number;
  dataset_id: number;
  dataset_slug: string;
  runs_count: number;
  mean: number | null;
  std: number | null;
  min: number | null;
  max: number | null;
  best: number | null;
  best_run_id: number | null;
  mean_aa: number | null;
  mean_kappa: number | null;
  avg_duration_sec: number | null;
  last_run_at: string | null;
}

export interface BenchmarkRankingRow {
  rank: number;
  model_id: number;
  slug: string;
  name: string;
  family: string;
  source_type: "native" | "external" | string;
  datasets_count: number;
  runs_count: number;
  mean_metric: number | null;
  mean_rank: number | null;
  best_metric: number | null;
}

export interface BenchmarkSummary {
  models_count: number;
  datasets_count: number;
  runs_count: number;
  cells_count: number;
}

export interface BenchmarkResponse {
  filters: Record<string, unknown>;
  datasets: BenchmarkDataset[];
  models: BenchmarkModel[];
  cells: BenchmarkCell[];
  ranking: BenchmarkRankingRow[];
  summary: BenchmarkSummary;
}

export type SweepValue = string | number | boolean;

export interface SweepPayload {
  model_id: number;
  dataset_version_id: number;
  split_id: number | null;
  params?: Record<string, unknown>;
  sweep: Record<string, Array<SweepValue>>;
  seeds?: number[];
  device?: string;
  stage?: string;
  tags?: string[];
  notes?: string;
}

export interface SweepResponse {
  group: { id: number; name: string } | null;
  runs: RunSummary[];
  total: number;
  combos: number;
  seeds: number[];
}

export interface BundleImportResponse {
  run: RunDetail;
  imported: {
    artifacts: number;
    checkpoints: number;
  };
  warnings: string[];
}
