import type { ChipColor } from "@/components/base/badges/chip";

export type TagVariant = "bold" | "subtle" | "caption";

export interface TagMeta {
  label: string;
  color: ChipColor;
  variant?: TagVariant;
}

export type TagDomain =
  | "run_status"
  | "dataset_status"
  | "model_status"
  | "user_role"
  | "account_status"
  | "system_status"
  | "disk_status"
  | "model_code"
  | "model_family"
  | "capability"
  | "input_type"
  | "backend"
  | "file_role"
  | "dataset_flag"
  | "run_tag"
  | "split_method"
  | "param_type"
  | "asset_flag"
  | "tmux_status"
  | "http_method"
  | "audit_result"
  | "paper_status"
  | "paper_partition";

const REGISTRY: Record<TagDomain, Record<string, TagMeta>> = {
  run_status: {
    queued: { label: "排队中", color: "neutral" },
    starting: { label: "启动中", color: "blue" },
    running: { label: "训练中", color: "cyan" },
    cancelling: { label: "取消中", color: "yellow" },
    completed: { label: "已完成", color: "lime" },
    failed: { label: "失败", color: "rose" },
    cancelled: { label: "已取消", color: "gray" },
  },
  dataset_status: {
    ready: { label: "完整", color: "lime" },
    needs_gt: { label: "缺少真值", color: "yellow" },
    ingesting: { label: "入库中", color: "blue" },
    failed: { label: "失败", color: "rose" },
  },
  model_status: {
    ready: { label: "就绪", color: "lime" },
    unavailable: { label: "环境未就绪", color: "rose" },
    unknown: { label: "未检测", color: "neutral" },
  },
  user_role: {
    admin: { label: "管理员", color: "blue" },
    researcher: { label: "研究员", color: "lime" },
    viewer: { label: "只读", color: "neutral" },
  },
  account_status: {
    active: { label: "启用", color: "lime" },
    inactive: { label: "停用", color: "rose" },
  },
  system_status: {
    ready: { label: "就绪", color: "lime" },
    failed: { label: "失败", color: "rose" },
  },
  disk_status: {
    ok: { label: "正常", color: "lime" },
    warning: { label: "空间不足", color: "yellow" },
    critical: { label: "空间严重不足", color: "rose" },
  },
  model_code: {
    source: { label: "源码", color: "blue" },
    reproduction: { label: "复现", color: "orange" },
  },
  model_family: {
    CNN: { label: "CNN", color: "neutral" },
    Transformer: { label: "Transformer", color: "neutral" },
    Mamba: { label: "Mamba", color: "neutral" },
    GCN: { label: "GCN", color: "neutral" },
    Classical: { label: "经典机器学习", color: "neutral" },
    Other: { label: "其他", color: "neutral" },
  },
  capability: {
    per_epoch_metrics: { label: "逐 epoch 指标", color: "lime" },
    classification_map: { label: "分类图", color: "lime" },
    checkpoints: { label: "权重文件", color: "cyan" },
    inference: { label: "推理", color: "blue" },
    sklearn: { label: "sklearn", color: "neutral" },
    requires_patch: { label: "需要切片", color: "purple" },
    input_type: { label: "输入", color: "neutral" },
    backend: { label: "后端", color: "neutral" },
  },
  input_type: {
    spectra: { label: "光谱向量", color: "neutral" },
    patch: { label: "切片", color: "neutral" },
    patch3d: { label: "三维切片", color: "neutral" },
  },
  backend: {
    torch: { label: "PyTorch", color: "neutral" },
    sklearn: { label: "scikit-learn", color: "neutral" },
    tensorflow: { label: "TensorFlow", color: "neutral" },
  },
  file_role: {
    cube: { label: "数据立方体", color: "blue" },
    gt: { label: "真值", color: "lime" },
    cube_gt: { label: "数据 + 真值", color: "cyan" },
    preview_rgb: { label: "RGB 预览", color: "purple" },
    preview_gt: { label: "真值预览", color: "purple" },
    train_mask: { label: "训练掩膜", color: "blue" },
    test_mask: { label: "测试掩膜", color: "orange" },
    split: { label: "划分文件", color: "gray" },
    log: { label: "日志", color: "gray" },
    checkpoint: { label: "权重文件", color: "cyan" },
    classification_map: { label: "分类图", color: "lime" },
    confusion_matrix: { label: "混淆矩阵", color: "purple" },
    history: { label: "训练历史", color: "neutral" },
    summary: { label: "结果摘要", color: "neutral" },
  },
  dataset_flag: {
    builtin: { label: "内置", color: "blue" },
  },
  run_tag: {
    imported: { label: "已导入", color: "blue" },
    paper: { label: "论文", color: "purple" },
    baseline: { label: "基线", color: "neutral" },
    ablation: { label: "消融", color: "orange" },
    smoke: { label: "冒烟", color: "yellow" },
    official: { label: "官方", color: "lime" },
    repro: { label: "复现", color: "cyan" },
  },
  tmux_status: {
    attached: { label: "已附加", color: "lime" },
    detached: { label: "后台运行", color: "neutral" },
  },
  http_method: {
    GET: { label: "GET", color: "cyan" },
    POST: { label: "POST", color: "blue" },
    PUT: { label: "PUT", color: "purple" },
    PATCH: { label: "PATCH", color: "orange" },
    DELETE: { label: "DELETE", color: "rose" },
  },
  audit_result: {
    success: { label: "成功", color: "lime" },
    failed: { label: "失败", color: "rose" },
  },
  paper_status: {
    unread: { label: "待读", color: "yellow" },
    reading: { label: "在读", color: "blue" },
    read: { label: "已读", color: "lime" },
  },
  paper_partition: {
    "1区": { label: "中科院 1 区", color: "rose" },
    "2区": { label: "中科院 2 区", color: "orange" },
    "3区": { label: "中科院 3 区", color: "yellow" },
    "4区": { label: "中科院 4 区", color: "neutral" },
    "会议": { label: "会议", color: "cyan" },
    "预印本": { label: "预印本", color: "purple" },
    "": { label: "未分区", color: "gray" },
  },
  asset_flag: {
    no_weight: { label: "无权重", color: "yellow" },
    best: { label: "best", color: "lime" },
  },
  param_type: {
    int: { label: "int", color: "blue" },
    float: { label: "float", color: "purple" },
    bool: { label: "bool", color: "lime" },
    select: { label: "select", color: "cyan" },
    str: { label: "str", color: "neutral" },
  },
  split_method: {
    ratio: { label: "百分比", color: "blue" },
    stratified_ratio: { label: "百分比", color: "blue" },
    fixed_count: { label: "每类固定数量", color: "purple" },
    stratified_fixed_count: { label: "每类固定数量", color: "purple" },
    reference: { label: "参考协议", color: "cyan" },
    reference_protocol: { label: "参考协议", color: "cyan" },
    predefined: { label: "预定义掩膜", color: "gray" },
    manual: { label: "手动每类", color: "orange" },
    manual_counts: { label: "手动每类", color: "orange" },
  },
};

const FALLBACK_COLORS: ChipColor[] = ["blue", "lime", "cyan", "purple", "yellow", "orange", "rose", "gray"];

function fallbackLabel(value: string) {
  if (!value) return "—";
  if (/[\u4e00-\u9fff]/.test(value)) return value;
  return value.replace(/[_-]+/g, " ");
}

function hashValue(value: string) {
  let hash = 0;
  for (let index = 0; index < value.length; index += 1) {
    hash = (hash * 31 + value.charCodeAt(index)) | 0;
  }
  return Math.abs(hash);
}

export function tagMeta(domain: TagDomain, value: string | null | undefined): TagMeta {
  const normalized = String(value ?? "").trim();
  const entry = REGISTRY[domain]?.[normalized] ?? REGISTRY[domain]?.[normalized.toLowerCase()];
  if (entry) return entry;
  return {
    label: fallbackLabel(normalized),
    color: FALLBACK_COLORS[hashValue(normalized) % FALLBACK_COLORS.length],
    variant: "caption",
  };
}

export function tagLabel(domain: TagDomain, value: string | null | undefined) {
  return tagMeta(domain, value).label;
}

export function statusMeta(value: string | null | undefined): TagMeta {
  const normalized = String(value ?? "").trim();
  const entry = REGISTRY.run_status[normalized]
    ?? REGISTRY.dataset_status[normalized]
    ?? REGISTRY.model_status[normalized]
    ?? REGISTRY.account_status[normalized];
  return entry ?? { label: fallbackLabel(normalized) || "未知", color: "neutral" };
}
