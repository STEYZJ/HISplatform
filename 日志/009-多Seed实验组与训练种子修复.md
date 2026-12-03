# 009 - 多 Seed 实验组与训练种子修复

## 上一步是什么

008 对 10 个代表性外部模型完成了真实 1 epoch smoke，并清理了 smoke run/split。平台恢复 0 run 状态，但还没有验证“同模型不同实验次数（多 seed 实验组）”的完整链路。

## 这一步做了什么

1. 在 Indian Pines 上创建 ratio split，使用 MLP 创建 `repeats=2` 的实验组（seed 42、43）。
2. 发现两次 run 的 OA 完全一致，检查 metrics_series 后发现 loss/逐类预测略有差异，但最终 OA 相同；根因是原生训练器没有在 run 开始时设置随机种子。
3. 在 `training/trainer.py` 中增加：
   - `random.seed(run.seed)`
   - `np.random.seed(run.seed)`
   - `torch.manual_seed(run.seed)`
   - `torch.cuda.manual_seed_all(run.seed)`
   - `deterministic` 选项控制 cudnn 确定性
4. 重新创建同配置实验组，验证：
   - group 自动生成 seeds `[42, 43]`
   - 两个 run 各自有独立 metrics/checkpoint
   - 聚合接口返回 mean/std/min/max
   - 对比预览支持只传 `group_ids`
5. 验证完成后删除 smoke runs、group、split 和本地 work 目录。

## 为什么这么做

- 用户明确要求“同一模型不同实验次数、阶段比对”。如果训练种子没有真正生效，多 seed 实验会退化成重复同一结果，均值和方差没有意义。
- 训练种子必须和 split 种子分离：split 固定保证可比性，模型/增强种子变化才产生真实的重复实验方差。

## 效果与验证

- 实验组创建、聚合、对比接口均正常。
- 两个 seed 的 Kappa/逐类预测出现差异，证明种子生效。
- 删除 smoke 后最终状态：14 数据集、25 模型、0 runs、0 groups、0 splits。
- 平台仍通过 7 个 pytest 用例和前端构建。

## 下一步要干什么

1. 对本轮代码/文档改动做 Git 提交；push 仍需用户完成 GitHub 认证。
2. 如需更严格的复现实验，增加 `worker_init_fn` 和按 epoch 变化的增强随机流（当前增强按 run seed + index 固定）。
3. 对全部外部模型补 2–3 seed 实验组 smoke，验证跨仓库的重复实验聚合。
