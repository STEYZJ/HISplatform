import { useState } from "react";
import { toast } from "sonner";
import { api } from "../api/client";
import type { DatasetVersion, Split } from "../types";
import { Spinner } from "./ui";

export function SplitForm({
  version,
  onCreated,
  compact = false,
}: {
  version: DatasetVersion;
  onCreated: (split: Split) => void;
  compact?: boolean;
}) {
  const [method, setMethod] = useState("stratified_fixed_count");
  const [seed, setSeed] = useState(42);
  const [trainCount, setTrainCount] = useState(20);
  const [trainRatio, setTrainRatio] = useState(0.1);
  const [valRatio, setValRatio] = useState(0.0);
  const [sampleSize, setSampleSize] = useState(25);
  const [useTrainAsVal, setUseTrainAsVal] = useState(true);
  const [loading, setLoading] = useState(false);

  const submit = async () => {
    setLoading(true);
    try {
      const payload: Record<string, unknown> = {
        method,
        seed,
        use_train_as_val: useTrainAsVal,
        val_ratio: valRatio,
      };
      if (method.includes("fixed") || method === "predefined") {
        if (method === "predefined" || method === "official") payload.sample_size = sampleSize;
        else payload.train_count_per_class = trainCount;
      }
      if (method.includes("ratio")) payload.train_ratio = trainRatio;
      const split = await api.createSplit(version.id, payload);
      toast.success("Split 已创建", { description: `${split.train_count} / ${split.val_count} / ${split.test_count}` });
      onCreated(split);
    } catch (error) {
      toast.error("创建 Split 失败", { description: (error as Error).message });
    } finally {
      setLoading(false);
    }
  };

  const classes = version.shape?.[0] && version.shape?.[1] ? `空间 ${version.shape[0]}×${version.shape[1]}` : "";
  return (
    <div className={compact ? "space-y-3" : "space-y-4"}>
      <div className={compact ? "grid gap-3 sm:grid-cols-2" : "grid gap-4 md:grid-cols-2"}>
        <div>
          <label className="label">划分方法</label>
          <select className="select" value={method} onChange={(event) => setMethod(event.target.value)}>
            <option value="stratified_fixed_count">逐类固定数量</option>
            <option value="stratified_ratio">逐类比例</option>
            <option value="reference">Reference Protocol</option>
            <option value="predefined">预定义 Train/Test 掩膜</option>
          </select>
        </div>
        <div>
          <label className="label">随机种子</label>
          <input
            className="input mono"
            type="number"
            value={seed}
            onChange={(event) => setSeed(Number(event.target.value))}
          />
        </div>
        {(method === "stratified_fixed_count" || method === "fixed_count") && (
          <div>
            <label className="label">每类训练样本数</label>
            <input
              className="input mono"
              type="number"
              min={1}
              value={trainCount}
              onChange={(event) => setTrainCount(Number(event.target.value))}
            />
          </div>
        )}
        {(method === "stratified_ratio" || method === "ratio") && (
          <div>
            <label className="label">训练比例</label>
            <input
              className="input mono"
              type="number"
              step={0.01}
              min={0.01}
              max={0.9}
              value={trainRatio}
              onChange={(event) => setTrainRatio(Number(event.target.value))}
            />
          </div>
        )}
        {(method === "predefined" || method === "official") && (
          <div>
            <label className="label">预定义样本档位（如 25）</label>
            <input
              className="input mono"
              type="number"
              value={sampleSize}
              onChange={(event) => setSampleSize(Number(event.target.value))}
            />
          </div>
        )}
        <div>
          <label className="label">验证集比例（从剩余池）</label>
          <input
            className="input mono"
            type="number"
            step={0.01}
            min={0}
            max={0.9}
            value={valRatio}
            onChange={(event) => setValRatio(Number(event.target.value))}
          />
        </div>
      </div>
      <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-400">
        <input
          type="checkbox"
          className="h-3.5 w-3.5 accent-cyan-400"
          checked={useTrainAsVal}
          onChange={(event) => setUseTrainAsVal(event.target.checked)}
        />
        没有独立验证集时，用训练集作为验证集（会产生乐观偏差，平台会标记）
      </label>
      <div className="flex items-center justify-between gap-3">
        <div className="text-[11px] text-slate-500">
          {classes} · {version.classes} 类 · {version.labeled_pixels.toLocaleString()} 标注像素
        </div>
        <button className="btn btn-primary btn-sm" onClick={submit} disabled={loading}>
          {loading && <Spinner className="h-3 w-3" />}
          创建 Split
        </button>
      </div>
    </div>
  );
}
