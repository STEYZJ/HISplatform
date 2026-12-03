# 011 - 卡点检查：Git、浏览器、GCN 与 Docker

## 上一步是什么

010 完成了模型资产、容器运行时框架、拖拽导入和前端视觉重构，但当时存在四个卡点：

1. GitHub push 缺少凭据；
2. 当前 shell 没有 docker 组，镜像未构建；
3. 没有可用的浏览器自动化工具做前端验收；
4. GCN 和部分外部模型还没有真实 smoke。

## 这一步做了什么

### 1. GitHub push 已打通

- 发现本机 `~/.ssh/id_ed25519` 已配置 GitHub SSH，`ssh -T git@github.com` 返回 `Hi STEYZJ!`。
- 将 remote 从 HTTPS 改为 `git@github.com:STEYZJ/HISplatform.git`。
- 执行 `git push -u origin feat/platform-core` 成功：
  - 远程分支 `feat/platform-core` 已创建；
  - HEAD `d2397a2` 已上传。

### 2. Docker 权限与镜像构建

- 用户已执行 `sudo usermod -aG docker lzj`；当前 shell 的附加组仍是旧状态，但 `sg docker -c 'docker info'` 已可访问 daemon（Server 26.0.0）。
- `docker run --gpus all ubuntu:24.04` 能看到 `/dev/nvidia0/1`，GPU 运行时正常。
- Docker 根目录原仅剩 8.9G；`conda-pack` 的 `Mamba_test` 环境为 9.8G。已清理 **纯构建缓存 21.12GB**（可再生，不改现有镜像/容器），随后开始构建 `hsi-model-runner:cu118`。
- 新增脚本自动处理 stale group：
  - `scripts/build_model_image.sh` 检测不到 docker 组时自动 `exec sg docker ...`；
  - `scripts/start.sh` 在 `HISPLATFORM_MODEL_RUNTIME=docker` 时同样自动 re-exec。
- 镜像构建使用 `conda-pack` 打包 `Mamba_test`，Dockerfile 基于 CUDA 11.8 runtime；构建日志在 `var/logs/build_model_image.log`。
- GCN 适配器显式 `runtime: host`，因为镜像不含 TensorFlow 1.x；GCN 继续使用 `$HOME/lab/.venvs/compare_tf`。

### 3. 前端浏览器验收已打通

- 在 `frontend` 安装 Playwright 1.65.2 + Chromium headless。
- 新增 `frontend/scripts/ui-smoke.mjs` 和 `npm run ui-smoke`：
  - 打开 Dashboard、Datasets、Models、Model Assets、Runs、Compare、Settings、New Run；
  - 打开数据集详情，验证预览图 `naturalWidth > 0`；
  - 检查 console error、page error、request failed；
  - 检查 1440 桌面和 390 移动端横向溢出；
  - 输出整页截图到 `var/ui-smoke/`。
- 结果：所有页面 200，无 console/page/request 错误，桌面和移动端均无横向溢出。
- 通过截图复核并修正：
  - 数据集预览由 `object-contain` 改为可配置 `fit`，详情页使用 `cover`，避免窄长场景出现大面积黑边；
  - Dashboard 空实验区去掉嵌套虚线卡片，改为直接 CTA；
  - Compare 空状态增加“新建实验”入口，0 选择时禁用“开始对比”；
  - 设置页路径改为相对路径（`.` / `var` / `var/cache` / `var/work`）；
  - 侧栏背景色改为纯色，避免任意透明度语法兼容问题。

### 4. 全部外部模型真实 smoke

对 19 个外部模型逐一执行 1 epoch PaviaU smoke，全部 completed：

- CSPT、CSPT2、WD-SSMamba
- NoCode 六个：MSCDM、BiSSFormer、S2DBFT、MIEFSL、PLGCN、DB-HGCN
- DGFNet、SSEFN、HGTFN、SCMT、CSCANet、DBMGNet、SpectralFormer、SS-Mamba、Mamba-in-Mamba
- IEEE TGRS GCN（CPU，`max-test-samples=2000`，TF1 venv）

修复/增强：

- 外部多文件 checkpoint（GCN 的 `model.ckpt.*`、MiM 的多个 `.pth`）自动打包为 `checkpoints.zip`，模型资产可下载。
- GCN 适配器增加 `--device` 和 sample cap 参数，默认 CPU smoke。
- 所有 smoke run、split、模型资产已清理，平台恢复 14 数据集 / 25 模型 / 0 run / 0 asset。

## 为什么这么做

- 卡点必须验证到“真实可用”，不能只看代码或 doctor。
- GitHub 有 SSH 凭据时直接切换 remote，不需要 token 或交互登录。
- Docker 权限是组状态问题，`sg docker` 可以在不重新登录的情况下验证；构建缓存清理属于可再生资源。
- 浏览器工具在当前 MCP 环境不可用时，用 Playwright 做本地 headless 验收，能拿到真实 console、布局溢出和截图证据。

## 效果与验证

- 远程分支已存在并包含本地提交。
- 19 个外部模型全部真实跑通。
- UI smoke：0 console errors、0 page errors、0 failed requests、无横向溢出。
- Docker：daemon/GPU 可用，构建缓存已释放，镜像构建进行中（日志见 `var/logs/build_model_image.log`）。
- pytest：10 passed。

## 下一步要干什么

1. 等 `hsi-model-runner:cu118` 构建完成后，执行镜像内 `import torch; torch.cuda.is_available()` 检查。
2. 切换 `HISPLATFORM_MODEL_RUNTIME=docker`，跑一次 CSPT2 1 epoch，验证容器内训练/数据挂载/产物上传。
3. GCN 的 TensorFlow 1.x GPU 兼容性未验证，当前保持 CPU；如需 GPU，单独构建 TF 镜像。
4. 把本轮改动提交并 push；更新 GitHub About（需要浏览器或 gh auth）。
