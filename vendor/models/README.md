# 外部模型源码副本

本目录保存 19 个外部对比模型所依赖的源码快照，供平台适配器和容器运行时使用。

- **原仓库只读**：快照来自 `../lab/对比模型`（相对本仓库根目录），复制过程不修改原仓库。
- **运行方式**：平台适配器指向 `vendor/models/compare/<repo>`；Docker 运行时把这个目录只读挂载进容器。容器镜像只提供 Python/CUDA 环境，不包含模型算法。
- **修改位置**：以后要适配模型，只修改这里的副本；原仓库保持不变。
- **不包含**：`.git`、数据集、权重、训练输出、日志、缓存、结果图片。小体积的 colormap 等代码资产保留在 `data/` 下。
- **来源审计**：`MANIFEST.json` 记录每个仓库的源路径、Git 修订、是否有未提交改动、复制文件数；每个仓库根目录的 `FILES.sha256` 记录逐文件哈希。

## 更新快照

```bash
python scripts/vendor_model_code.py --clean
```

该命令会重新从 `../lab/对比模型` 读取源码并覆盖 `vendor/models/compare`，不会写回原仓库。

## 当前快照

- 15 个目录：14 个模型仓库 + 共享的 `common_hsi`。
- 406 个文件，约 2.9 MB（不含数据集和权重）。
- 19 个外部模型的 doctor 全部通过；CSPT2（Docker）、SpectralFormer（data 链接）、IEEE TGRS GCN（host TF）已用 1 epoch 真实训练验证。
