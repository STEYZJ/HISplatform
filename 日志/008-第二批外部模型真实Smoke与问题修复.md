# 008 - 第二批外部模型真实 Smoke 与问题修复

## 上一步是什么

006/007 完成了首轮验证、清理、Git 本地提交和 push 凭据阻塞记录。首轮只对 CSPT2、NoCode MSCDM 做了真实外部 smoke；其余适配器只通过 doctor。

## 这一步做了什么

### 1. 对 10 个外部模型执行真实 1 epoch smoke（PaviaU）

| 模型 | 结果 | 关键产物 |
| --- | --- | --- |
| WD-SSMamba | 完成，OA 56.27 | best.pt、prediction_color/labels、summary |
| DGFNet | 完成，OA 49.81 | best_model.pt、prediction_color/labels |
| SSEFN | 完成，OA 22.86 | best.pth、prediction_color/labels、result.txt |
| SCMT | 完成，OA 28.38 | recorder JSON、prediction_color/labels |
| SpectralFormer | 完成，OA 3.83 | summary.txt、prediction_color/labels |
| HGTFN | 完成，OA 14.00 | best_model.pt、HGCN-MHF_*.png |
| CSCANet | 完成，OA 27.54 | .pth、classification_maps/*.png、report txt |
| DBMGNet | 完成，OA 9.07 | .pth、日志解析 |
| SS-Mamba | 完成，OA 57.17（修复 scale 后重跑） | OA_*.png、_end.txt |
| Mamba-in-Mamba | 完成，OA 40.85 | prediction_color/labels、.pth |

### 2. 修复的问题

1. **`FileRecord.object_key` 唯一约束**：删除 split/run 后对象 key 会被复用（例如新的 split id 又变成 1），旧 FileRecord 残留导致插入冲突。`register_stored` 改为按 object_key 查找并更新已有记录。
2. **SpectralFormer 相对数据路径**：脚本读取 `./data/AVIRIS_colormap.mat`，sandbox cwd 下不存在。适配器新增 `sandbox_links: ["data"]`，把仓库 `data/` 软链到 run 工作目录。
3. **SS-Mamba 指标 scale**：结果文本已经是 0–100，适配器误用 scale=1，导致 OA 316.46。改为 scale=100 后重跑，OA=57.17。
4. **MiM checkpoint glob**：MiM 保存 `.pth`，适配器原来匹配 `*.pt`；改为 `**/*.pth`。
5. **HGTFN 分类图 glob**：实际文件名为 `HGCN-MHF_<dataset>_<n>_<oa>.png`，已加入 artifact glob。
6. **DBMGNet cwd**：它需要仓库相对 `data/`，且日志写 cwd；使用 sandbox + `data` symlink，不污染外部仓库。
7. **重复 result_json 上传**：删除 runner_external 中与 artifact glob 重复的 result 文件上传，消除 `files.object_key` 冲突。

### 3. 结果与清理

- 外部 19 个模型中，18 个已有真实 smoke 或 doctor ready；GCN 为 TF1，doctor ready，真实训练尚未执行。
- 所有 smoke 完成后，已删除 12 个 smoke run、对应 artifacts/checkpoints 和 PaviaU smoke split，平台恢复 0 run / 0 split。
- 本地 `var/work/run_*`、`var/logs/run_*` 已清理。
- `docs/model-matrix.md` 增加“实际 smoke”列，并更新 README 的中英文状态。

## 为什么这么做

- doctor 只能证明入口/import 可用，不能证明参数拼接、数据根、结果解析、产物 glob 真的正确。
- 真实 smoke 暴露了文件 key 复用、相对数据目录、metric scale、checkpoint 扩展名等只有运行时才会出现的问题。
- 每发现一个问题就修适配器/服务层，而不是把失败写进“模型不可用”，保证后续正式实验可复现。

## 效果与验证

- 10 个代表性外部模型真实跑通；覆盖 JSON、文本、stdout/log 三类结果解析。
- 平台仍保持 25 个模型全部 ready（GCN 使用 TF venv doctor 通过）。
- 外部模型运行不修改原仓库源码；DBMGNet 的日志/输出被限制在 run 工作目录。
- 指标范围统一为 0–100；个别模型的 per-class/confusion 缺失会显示为空，不伪造。

## 下一步要干什么

1. 对 CSPT、NoCode 其余五个、GCN 做 1 epoch smoke，或明确记录为“未实际训练”。
2. 对已跑通的外部模型补充 2–3 seed 实验组验证（同模型不同实验次数）。
3. 补前端真实浏览器 E2E（浏览器工具在当前会话不可用，需在可用环境执行）。
4. 重新提交本轮适配器/文档改动，并在 GitHub 认证后 push。
