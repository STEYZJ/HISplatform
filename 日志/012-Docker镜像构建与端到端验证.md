# 012 - Docker 镜像构建与端到端验证

## 上一步是什么

011 打通了 Git push、浏览器验收、全部外部模型 smoke，并开始构建 `hsi-model-runner:cu118`。首次 Docker 构建失败：Docker daemon 配置了 `127.0.0.1:7890` 代理，但代理未运行，无法拉取 `nvidia/cuda` 基础镜像。

## 这一步做了什么

1. 改用本机已有的 `ubuntu:24.04` 作为基础镜像，避免构建时访问 registry。
2. 镜像内只放 conda-pack 的 `Mamba_test` 环境；CUDA 用户态库来自 conda env，NVIDIA Container Runtime 注入驱动库。
3. 清理可再生的 Docker build cache（约 21GB）和 dangling images（约 3.14GB），为 4.9GB 的 conda-pack tar 和 15.9GB 镜像腾出空间。
4. 使用 `conda-pack` 打包 9.8GB 的 `Mamba_test` 环境（tar 约 4.9GB），构建成功：
   - 镜像：`hsi-model-runner:cu118`，15.9GB
   - 基础：`ubuntu:24.04`（本地）
   - 运行用户：`--user uid:gid`
5. 容器内验证：
   ```text
   Python 3.8.20
   torch 2.3.1+cu118
   torch.cuda.is_available() = True
   device_count = 2
   ```
6. 平台端到端 Docker 验证：
   - `.env` 设置 `HISPLATFORM_MODEL_RUNTIME=docker`
   - `scripts/start.sh` 自动通过 `sg docker` 重启 API
   - 创建 PaviaU split，CSPT2 在容器内训练 1 epoch
   - 完成 33.1s，OA 6.50，结果 JSON/混淆 npz/split 产物上传成功
   - 模型资产自动生成（CSPT2 无 checkpoint，资产 `checkpoint=null`，如实标记）
   - smoke 产物已清理，平台恢复 0 run / 0 asset
7. 修复外部多文件 checkpoint：GCN/MiM 的多个权重文件会自动打包成 `checkpoints.zip`，避免模型资产只拿到其中一个文件。
8. 浏览器验收继续通过：
   - Playwright 检查 8 个页面 + 数据集详情 + 模型导入弹窗 + 移动端导航
   - 0 console errors、0 page errors、0 failed requests
   - 1440/390 宽度均无横向溢出
9. Git push 已打通：SSH remote 成功推送 `feat/platform-core`。

## 为什么这么做

- 环境兼容性问题的根源是各仓库依赖不同；镜像把整个可用环境固定下来，宿主机只负责调度和挂载数据。
- 用本地基础镜像避免外网 registry/proxy 成为构建单点。
- 外部仓库只读挂载，训练输出和日志限制在 run 工作目录。
- checkpoint bundle 保证“模型资产”可下载完整权重，而不是只下载一个分片。

## 效果与验证

- Docker 运行时真实可用，容器内 GPU 可用，CSPT2 完整训练链路通过。
- 当前 `.env` 使用 Docker 运行时；GCN 适配器显式 `runtime: host`，因为它需要 TensorFlow 1.x venv。
- 当前状态：14 数据集、25 模型、0 run、0 asset、0 split。
- 测试：10 passed。
- UI smoke：全部页面/弹窗/移动导航通过。
- Git：远端 `feat/platform-core` 已包含 `6868c3b`；本轮 Docker/文档改动待提交。

## 剩余边界

1. **Docker 根目录空间**：`/` 剩余约 12GB，镜像 15.9GB。后续构建更多镜像前建议把 Docker data-root 迁到 `/data2/lzj/HISplatform/var/docker`（需要 sudo/停 Docker，属于系统级操作）或清理未使用镜像。
2. **GCN GPU**：TensorFlow 1.x 在 CPU smoke 通过；GPU 未验证，当前适配器保持 host + CPU。
3. **全部外部模型的 Docker 路径**：只对 CSPT2 做了 Docker 真实训练；其余模型使用 host 环境真实 smoke。它们在镜像内的依赖已打包，但仍建议逐个跑 1 epoch 验证。
4. **GitHub About**：仍需在 GitHub 网页或 `gh auth login` 后填写中英文描述。

## 下一步要干什么

1. 提交并 push 本轮 Docker/文档改动。
2. 如需要，再对 WD-SSMamba（mamba_ssm）和 NoCode 做 Docker 1 epoch smoke。
3. 规划 Docker data-root 迁移到工作目录，避免根盘继续吃紧。
4. 用 UI 真实创建一次正式实验，留下第一条正式实验/模型资产。
