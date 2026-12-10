# HISplatform · 高光谱图像分类实验平台

中文 | [English](README.md) | [架构设计](docs/architecture.md)

HISplatform 是一个本地优先的高光谱图像（HSI）分类实验平台。它把数据集入库、训练/验证/测试划分、模型训练、指标与产物记录、实验对比放在同一个工作区里，后端使用 FastAPI + SQLite + MinIO，前端使用 React 19 + Vite 8 + Tailwind CSS 4，界面组件来自 BoardUI 免费组件库（基于 React Aria Components）。

当前版本为 `0.1.0`，面向单机实验：API 默认只监听本机，训练任务由平台调度器在独立 tmux 会话中执行，断线或 API 重启不会中断训练。平台包含本机多用户账号、角色权限和用户管理，不包含多节点调度。

## 目录

- [功能特性](#功能特性)
- [当前状态与边界](#当前状态与边界)
- [架构概览](#架构概览)
- [目录结构](#目录结构)
- [快速开始](#快速开始)
- [配置说明](#配置说明)
- [界面页面](#界面页面)
- [典型工作流](#典型工作流)
- [模型集成状态](#模型集成状态)
- [数据库与对象存储设计](#数据库与对象存储设计)
- [新增外部适配器](#新增外部适配器)
- [测试与验证](#测试与验证)
- [故障排查](#故障排查)
- [隐私、许可与数据合规](#隐私许可与数据合规)
- [相关文档](#相关文档)

## 功能特性

- **数据集入库**：扫描本地目录或通过页面上传 `.mat`、`.npy`、`.npz`、`.tif/.tiff`、官方 split 掩膜等文件，也支持直接上传 `.zip`、`.tar`、`.tar.gz` 等压缩包（单个最大 5 GB，自动解压并做路径安全校验）；自动识别三维 cube 和二维 GT，统计类别与标注像素数，生成 RGB/GT 预览图。
- **版本化数据集**：同一数据集可保留多个版本；每个版本有形状、波段数、数据类型、类别表、文件清单和警告信息。
- **多数据集实验**：先选模型，再多选该模型支持的数据集；同一套参数和划分方式会分别在每个数据集上创建实验。
- **数据划分**：支持自动默认、逐类比例、每类固定数量、手动填写每类 train/val/test，以及已有划分和数据集参考协议。
- **Split 指纹**：split 保存为 `.npz` 并计算内容指纹；相同版本和相同划分内容自动复用，保证实验可追溯。
- **原生模型训练**：SVM、MLP、1D-CNN、2D-CNN、3D-CNN、HybridSN；支持 PCA、patch、数据增强、AMP、cosine/step 调度、早停。
- **逐 epoch 指标**：OA、AA、Kappa、逐类 accuracy/F1/support、混淆矩阵；每个 epoch 落库，前端可实时查看曲线和日志。
- **checkpoint 与分类图**：保存 best/last checkpoint；训练后生成全场景分类图；原生 PyTorch 模型可从 checkpoint 发起推理 run（SVM 的 joblib 推理尚未接入）。
- **实验管理**：单 run 或多 seed 实验组；stage、tags、notes；排队、GPU 选择、取消、重试、删除。
- **对比中心**：按 run 或实验组比较最终指标、训练曲线、逐类精度、混淆矩阵、分类图和配置差异；提示 split/数据集不一致；支持 JSON/CSV/Markdown 导出。
- **BoardUI 界面系统**：使用 BoardUI 免费组件和设计 token（侧栏、统计卡、表格、表单、弹窗、Toast、图表、登录卡等），统一固定侧栏 + 居中内容区、清晰的主次层级、数字右对齐和语义色；支持明暗主题与移动端抽屉导航。
- **侧栏全局搜索**：搜索实验（名称、模型、数据集、备注）、模型、数据集、模型资产和论文库，结果可直接跳转详情；支持 `Ctrl/⌘ + L` 聚焦。
- **多用户与权限**：管理员、研究员、只读三种角色；首次访问创建管理员；支持添加用户、调整角色、停用账号和重置密码；实验记录显示创建者，只读用户不能修改平台数据。
- **操作日志**：管理员可从团队菜单进入「操作日志」，查看登录、退出、页面数据读取（GET）和所有写操作（POST/PUT/PATCH/DELETE）的用户、角色、路径、结果、IP、耗时和时间；相同用户对同一路径/查询的 GET 在 5 分钟内合并，避免轮询刷屏；支持按用户、方法、结果和时间筛选。
- **资源开销记录**：训练期间每 3 秒采样 GPU 显存/利用率、CPU 和内存峰值；run 详情展示资源开销，调度器用同模型历史峰值避免在显存不足的 GPU 上启动新实验。
- **对象存储分层**：SQLite 保存元数据、索引和指标；MinIO/本地对象存储保存数据集、split、checkpoint、分类图、日志等大文件。
- **模型注册表**：原生模型和外部模型统一登记；外部模型通过 YAML 适配器描述入口、参数、日志和结果格式；每个模型详情附对应论文的标题、作者、期刊、DOI 和可用时的本地 PDF。
- **论文库**：侧栏「论文库」集中管理阅读文献；上传单个 PDF 或包含多篇 PDF 的 ZIP/TAR 压缩包（单个文件/压缩包最大 5 GB，单包最多 10000 篇），上传时自动从 PDF、文件名和 Crossref/arXiv 补全标题、作者、期刊/会议、年份、DOI、摘要和中科院分区（只填空白字段）；平台按 PDF 文件 SHA-256、正文指纹、DOI、规范化标题和近似标题核对，文件相同或正文相同都不会重复入库，并提供「检查重复」报告；可按期刊、年份、分区、标签、阅读状态和收藏筛选；关键词从标题、摘要和正文自动提取，卡片和详情页展示，点击卡片关键词会填入搜索框；搜索覆盖标题、作者、期刊、关键词、摘要、笔记和 PDF 正文，并支持标题/作者/期刊的模糊匹配；详情页直接阅读 PDF。
- **论文知识图谱与知识库**：侧栏「知识库」从论文、作者、期刊/会议、标签、关键词、年份和分区实时生成关系图谱；Obsidian 风格力导向布局，节点可拖拽，拖拽时关联节点实时跟随；画布支持平移、滚轮缩放、自动避让标签和适应视图；支持节点类型筛选、点击节点查看关联论文；「实体索引」支持搜索和分页；每 15 秒自动检查论文变化；可导出 Obsidian 兼容的 Markdown 仓库（YAML frontmatter、`[[wikilink]]`、Obsidian 标签），在 Obsidian 中打开即可看到同源图谱。
- **AI 智能体（Orca）**：侧栏「智能体」直接嵌入 Orca 自带的完整 Web 客户端（需要本机安装并运行 [Orca](https://orca.dev/download)）。平台只做运行时检测、仓库注册、配对链接和 iframe 承载，并把 Orca 的 HTTP/WebSocket 同源代理到 `/orca/` 下，因此浏览器只需要访问平台端口；会话、模型/CLI 路由、工具调用、终端、工作区、权限、插件与自动化全部由 Orca 提供。可用 agent 以 `orca agent installed` 为准（本机为 Claude、Codex、OpenCode 等）。平台另外提供受控的适配 API（文献补全、数据集桥接、模型诊断）。四条自动流程（文献上传补全、模型包适配、数据集桥接、不支持数据集改脚本）默认交给 **ZCode + DeepSeek** 后台任务执行；设置页可逐项切换为旧后端实现或关闭。Orca 随平台启动/关闭（已运行的实例只会被复用，不会被平台停止）。ZCode 只用于后台自动任务；当前安装的 ZCode 交互式 TUI 有 `.ts` 加载问题，Orca 手动 agent 请使用 Claude/Codex/OpenCode。
- **模型资产**：每次训练完成自动生成一个不可变模型资产（绑定 run 与 best checkpoint），可重命名、下载、回到实验；页面按基模型分组，展开后先看到来自模型文件夹的代码变体，再看到按数据集/种子/参数区分的实验记录，新训练不会覆盖旧记录。
- **容器化运行**：外部模型可切换到 Docker 运行时，把依赖环境打包进镜像，避免各仓库 Python/CUDA 依赖冲突；镜像构建脚本和运行参数已提供。
- **拖拽导入**：数据集支持整页拖拽自动入库；模型包支持拖拽 `.zip`（含 `adapter.yaml`，最大 5 GB）导入，后续可接 agent 自动生成适配清单。

## 当前状态与边界

已实现并验证：

- 数据集入库、版本管理、类别统计、预览。
- 多种 split 方式（比例、每类固定、手动每类、参考协议、预定义掩膜）、split 指纹、split `.npz` 持久化。
- 六种原生模型的训练；SVM 走 scikit-learn，其余走 PyTorch。
- 指标、逐类指标、混淆矩阵、checkpoint、分类图。
- 原生 PyTorch 模型 checkpoint 推理；SVM（scikit-learn/joblib）推理尚未接入。
- 单 run/多 seed 实验组、调度、取消、重试、日志 SSE。
- 对比预览、保存和导出。
- 论文库：PDF 上传与本地导入、元数据/标签、阅读状态（待读/在读/已读）、收藏、阅读笔记、搜索筛选和删除。
- 当前验证链路：synthetic 数据集 → split → 原生 MLP 训练 → metrics/checkpoints/classification map → inference；API 端点可响应；前端 TypeScript 构建通过。验证使用隔离的测试数据库/对象目录；本次文档整理未运行训练，也未修改数据。

仍在进行中/已知边界：

- **外部模型适配器**：`adapters/` 已登记 19 个外部模型（CSPT/CSPT2、WD-SSMamba、NoCode 六个、DGFNet、SSEFN、HGTFN、SCMT、CSCANet、DBMGNet、SpectralFormer、SS-Mamba、Mamba-in-Mamba、IEEE TGRS GCN）。25 个模型 doctor 均为 ready；其中 GCN 使用 `$HOME/lab/.venvs/compare_tf` 的 TensorFlow 1.x 兼容环境。19 个外部模型全部完成真实 1 epoch smoke（PaviaU），包括 CSPT、CSPT2、WD-SSMamba、NoCode 六个、DGFNet、SSEFN、HGTFN、SCMT、CSCANet、DBMGNet、SpectralFormer、SS-Mamba、Mamba-in-Mamba 和 GCN（CPU）；原生 MLP/1D-CNN 也已完成真实训练。
- **外部模型能力差异**：CSPT2/SCMT/SpectralFormer/SS-Mamba 无 checkpoint；CSPT/CSPT2/NoCode 无分类图；DBMGNet 仅日志解析；平台在模型库中按能力标记，不伪造产物。
- **自动化测试**：已有 50 个 pytest 用例，覆盖统一 5 GB 上传上限、论文压缩包数量上限、入库（含 ZIP/TAR 数据集压缩包上传与多级目录解压）、split 指纹、原生训练、API、外部适配器、Docker 命令构造、模型包导入、论文库（压缩包、去重、分区/关键词筛选、内容/模糊搜索）和知识图谱/Obsidian 导出。
- **数据库迁移**：当前使用 SQLAlchemy `Base.metadata.create_all`，没有 Alembic 迁移脚本。

## 架构概览

```text
浏览器
  │  React SPA（frontend，React 19/Vite 8/Tailwind 4/BoardUI）
  ▼
FastAPI（backend/hsi_platform）
  ├─ SQLite（var/hsi.db）：元数据、参数、指标、索引
  ├─ MinIO（bucket: hsi-platform）：数据集、split、checkpoint、分类图、日志
  ├─ RunScheduler（API 进程内线程）：排队、并发限制、GPU 选择、取消
  └─ runner 子进程（python -m hsi_platform.runner）
       ├─ 原生训练/推理（training/）
       └─ 外部模型子进程（services/runner_external.py + adapters/*.yml）
```

更完整的组件、数据流和数据库表说明见 [docs/architecture.md](docs/architecture.md)。

## 目录结构

```text
HISplatform/
├── backend/hsi_platform/
│   ├── main.py                 # FastAPI 应用、静态页面、SPA 回退
│   ├── config.py               # pydantic-settings 配置（HISPLATFORM_*）
│   ├── db.py                   # SQLite 引擎、会话、PRAGMA
│   ├── models.py               # SQLAlchemy 3NF 模型（42 张表）
│   ├── schemas.py              # 请求/响应 Pydantic 模型
│   ├── runner.py               # 单个 run 的子进程入口
│   ├── catalog.py              # 已知数据集目录与类别名
│   ├── data/
│   │   └── reference_protocols.json
│   ├── api/                    # system/datasets/models/runs/groups/comparisons/papers/files/agent 路由
│   ├── services/               # 对象存储、入库、split、调度、适配器、记录、对比、论文库、知识图谱、agent
│   └── training/               # 原生模型、pipeline、trainer、inference、metrics
├── frontend/
│   ├── components/             # BoardUI 免费组件（源码自有，@/ 别名引用），含 agent 页面组件
│   ├── pages/                  # Dashboard/Datasets/Models/Papers/Knowledge/Agent/Runs/NewRun/Compare/...
│   ├── lib/                    # REST + SSE 客户端与格式化工具
│   ├── src/
│   │   ├── layout/AppFrame.tsx # 侧栏 + 面包屑 + 页面头部 + 内容居中
│   │   └── components/         # 图表、运行表格、通用 Surface/StatusChip 等
│   ├── scripts/ui-smoke.mjs    # Playwright 页面验收
│   ├── styles/globals.css      # BoardUI 设计 token
│   └── vite.config.ts          # 开发端口 5174，代理 /api -> 127.0.0.1:8010
├── adapters/                   # 外部模型 YAML 适配器（指向 vendor 源码副本）
├── vendor/models/              # 19 个外部模型的源码副本（不含数据/权重/输出）
├── scripts/                    # 环境、MinIO、启动/停止、数据入库
├── tests/                      # pytest 自动化测试
├── docs/
│   ├── architecture.md         # 架构、数据流、3NF、对象存储布局
│   └── report/                 # 组会汇报材料：讲稿、截图、五张图（drawio / png / svg）
├── 日志/                       # 编号工作日志
├── var/                        # 本地运行时目录（gitignore）
├── data/
│   ├── dataset/                # 项目内数据集副本（gitignore）
│   ├── literature/             # 模型论文 PDF 本地副本（gitignore；论文库可一键导入）
│   └── tmp/、cache/            # 上传临时目录/缓存
├── pyproject.toml
├── environment.txt
└── README.md / README.zh-CN.md
```

`var/`、`data/tmp/`、`.env`、`*.db`、`frontend/dist/`、`node_modules/` 等已在 `.gitignore` 中排除，不应提交。

## 快速开始

### 前置条件

- Linux x86_64。
- Conda（脚本默认使用 `~/miniconda3`）。
- Node.js 22+ 与 npm（当前环境为 Node 22.20.0、npm 10.9.3）。
- 可选 NVIDIA GPU；没有 GPU 时平台会使用 CPU。
- `tmux`（默认运行器模式；没有 tmux 时会回退到普通子进程）。
- 可访问 MinIO 下载地址，或准备本地 `var/bin/minio`；也可以使用本地对象存储回退。

### 1. 获取代码并准备配置

```bash
git clone https://github.com/STEYZJ/HISplatform.git
cd HISplatform
cp .env.example .env
```

编辑 `.env`，至少确认：

- `HISPLATFORM_MINIO_*`：MinIO 地址、bucket、访问凭据；不要沿用示例凭据做非本地部署。
- `HISPLATFORM_DATASET_SOURCE_ROOT`：项目内数据集根目录，默认 `data/dataset`。
- `HISPLATFORM_EXTERNAL_REPOS_ROOT`：项目内对比模型源码目录，默认 `vendor/models/compare`。
- `HISPLATFORM_API_PORT`：默认 8010。
- `HISPLATFORM_DATABASE_URL`：默认 `sqlite:///var/hsi.db`。

本地 `.env` 包含环境相关的外部数据路径，已被 `.gitignore` 排除，不要提交。

### 2. 创建 Python 环境

```bash
bash scripts/setup_env.sh
```

该脚本会：

- 如果 `hsi-platform` conda 环境不存在，则从本机已有的 `HIS_test` 克隆。
- `pip install -e ".[dev]"` 安装平台和开发依赖。
- 检查 PyTorch 与 CUDA。
- 如果 `frontend/node_modules` 不存在，执行 `npm install`。

如果你的机器没有 `HIS_test` 环境，请手动创建：

```bash
conda create -n hsi-platform python=3.10 -y
conda activate hsi-platform
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

精确版本参考 [environment.txt](environment.txt)。

### 3. 安装并启动 MinIO

```bash
bash scripts/setup_minio.sh
```

脚本会把 MinIO 二进制下载到 `var/bin/minio`。`scripts/start.sh` 会自动调用 `scripts/start_minio.sh` 启动 MinIO：

- S3 地址：`127.0.0.1:9000`
- 控制台：`127.0.0.1:9001`
- 数据目录：`HISPLATFORM_MINIO_DATA_DIR`，默认 `var/minio-data`（项目内，已 gitignore）

如果不需要 MinIO，可在 `.env` 中设置：

```bash
HISPLATFORM_STORAGE_BACKEND=local
```

对象会写入 `var/objects/`。

### 4. 导入数据集

数据集默认从项目内 `data/dataset/` 读取（已 gitignore，不随仓库分发）。首次部署时把原始数据集复制进来，例如：

```bash
mkdir -p data
rsync -a --exclude='.git' ../lab/Mamba_test/dataset/ data/dataset/
```

也可以把 `HISPLATFORM_DATASET_SOURCE_ROOT` 指向别的目录，但平台不会写回该目录。

推荐先激活环境，再从项目根目录执行：

```bash
source ~/miniconda3/etc/profile.d/conda.sh
conda activate hsi-platform
python scripts/ingest_all_datasets.py
```

常用参数：

```bash
# 指定源目录
python scripts/ingest_all_datasets.py --source ../path/to/datasets

# 只导入指定目录名
python scripts/ingest_all_datasets.py --only Indian_pines PaviaU

# 已有数据集也创建新版本
python scripts/ingest_all_datasets.py --force
```

也可以直接使用页面“数据集 → 从源目录入库”，或上传文件 / 压缩包。

### 5. 启动平台

```bash
bash scripts/start.sh
```

脚本会：

1. 激活 `hsi-platform` 环境并加载 `.env`。
2. 启动 MinIO（`HISPLATFORM_STORAGE_BACKEND=minio` 时）。
3. 如果 `frontend/dist/index.html` 不存在，执行 `npm install && npm run build`。
4. 启动 uvicorn 并等待 `/api/health` 通过。

访问：

- 平台页面：<http://127.0.0.1:8010>
- API 文档：<http://127.0.0.1:8010/api/docs>
- 健康检查：<http://127.0.0.1:8010/api/health>

停止：

```bash
bash scripts/stop.sh
```

### 开发模式

```bash
bash scripts/dev.sh
```

开发模式启动 MinIO、Vite（5174）和带 `--reload` 的 API。开发模式 API 与 Vite 代理均使用 8010；如果修改 `.env` 端口，请同步修改 `frontend/vite.config.ts`。

### 手动启动后端

```bash
source ~/miniconda3/etc/profile.d/conda.sh
conda activate hsi-platform
uvicorn hsi_platform.main:app --host 127.0.0.1 --port 8010
```

如果包没有以 editable 模式安装，可在项目根目录使用：

```bash
PYTHONPATH=backend uvicorn hsi_platform.main:app --host 127.0.0.1 --port 8010
```

## 配置说明

配置来自 `.env` 和 `HISPLATFORM_*` 环境变量，优先级高于 `config.py` 默认值。

| 变量 | 默认/示例 | 说明 |
| --- | --- | --- |
| `HISPLATFORM_DATABASE_URL` | `sqlite:///var/hsi.db` | SQLite 数据库地址 |
| `HISPLATFORM_STORAGE_BACKEND` | `minio` | `minio` 或 `local` |
| `HISPLATFORM_MINIO_ENDPOINT` | `127.0.0.1:9000` | MinIO S3 地址 |
| `HISPLATFORM_MINIO_ACCESS_KEY` | 本地示例值 | MinIO 访问键；不要提交真实凭据 |
| `HISPLATFORM_MINIO_SECRET_KEY` | 本地示例值 | MinIO 密钥；不要提交真实凭据 |
| `HISPLATFORM_MINIO_BUCKET` | `hsi-platform` | 对象存储 bucket |
| `HISPLATFORM_MINIO_SECURE` | `false` | 是否使用 HTTPS |
| `HISPLATFORM_MINIO_DATA_DIR` | `var/minio-data` | MinIO 数据目录（项目内，gitignore） |
| `HISPLATFORM_DATASET_SOURCE_ROOT` | `data/dataset` | 项目内数据集根目录（gitignore） |
| `HISPLATFORM_EXTERNAL_REPOS_ROOT` | `vendor/models/compare` | 项目内对比模型源码目录 |
| `HISPLATFORM_MAX_CONCURRENT_RUNS` | `1` | 同时运行的 run 数；SQLite 单机建议 1 |
| `HISPLATFORM_DEFAULT_DEVICE` | `auto` | 默认设备 |
| `HISPLATFORM_RUNNER_MODE` | `tmux` | `tmux` 或 `process`；tmux 断线不中断 |
| `HISPLATFORM_TMUX_SESSION_PREFIX` | `hsi-run` | tmux 会话名前缀 |
| `HISPLATFORM_AUTH_SESSION_DAYS` | `7` | 登录会话有效天数 |
| `HISPLATFORM_AUTH_COOKIE_SECURE` | `false` | HTTPS 部署时设为 `true` |
| `HISPLATFORM_API_HOST` | `127.0.0.1` | API 监听地址 |
| `HISPLATFORM_API_PORT` | `8010` | API 端口（`.env` 示例） |

`config.py` 默认端口为 8000，`.env` 中设置为 8010；`scripts/start.sh` 和 `scripts/dev.sh` 加载 `.env` 后使用 8010。

## 界面页面

| 页面 | 路径 | 主要功能 |
| --- | --- | --- |
| 仪表盘 | `/` | 数据集/模型/实验计数，对象存储与 GPU 状态，最近/运行中/OA 最高的实验，按用户切换的贡献热力图，当前队列（可点击切换调度队列 / tmux 会话，含所属用户） |
| 数据集 | `/datasets` | 搜索、从源目录入库、上传文件或 ZIP/TAR 压缩包（自动解压）、预览缩略图；卡片显示数据集发布时间；管理员可在详情页删除数据集 |
| 数据集详情 | `/datasets/:id` | 版本、形状、波段、类别、标注像素、发布时间、RGB/GT 预览、来源论文、文件列表、split 创建/删除、类别名展示（可通过 PATCH API 修改） |
| 模型库 | `/models` | 按 family 分组；同一基模型下展示不同代码变体（来自模型文件夹）；卡片显示期刊与发表年份；支持关键词、期刊来源、发表年份筛选；同步注册表、环境自检（doctor）；管理员可删除模型（从库移除，历史保留） |
| 模型详情 | `/models/:id` | 来源、入口、Python、适配器、能力、该模型的历史 run、对应文献（标题/作者/期刊/DOI，可打开本地 PDF） |
| 模型资产 | `/model-assets` | 按基模型分组；支持按基模型、数据集、日期和关键词筛选；展开查看代码变体和模型资产（数据集/种子/参数），重命名、下载 checkpoint、回到实验；管理员可删除模型资产 |
| 论文库 | `/papers` | 上传单个 PDF 或 ZIP/TAR 压缩包并自动识别元数据与中科院分区；平台按文件 SHA-256、正文指纹、DOI 和标题去重，并提供「检查重复」报告；一键导入 `data/literature/` 已有文献；按期刊、年份、分区、标签、阅读状态和收藏筛选；关键词自动提取，卡片/详情可见，点击卡片关键词填入搜索框；搜索标题、作者、期刊、关键词、摘要、笔记和 PDF 正文，支持模糊匹配；列表每页 18 篇分页；卡片可收藏、编辑和删除 |
| 知识库 | `/knowledge` | 论文—作者—期刊/会议—标签—关键词—年份—分区知识图谱；Obsidian 风格力导向画布，节点可拖拽、关联跟随、平移缩放、标签避让；类型筛选、节点详情、实体索引搜索/分页；每 15 秒自动检查更新；导出 Obsidian 兼容 Markdown 仓库 |
| 智能体 | `/agent` | 嵌入 Orca 自带完整 Web 客户端（Claude/Codex/OpenCode、终端、worktree、插件等）；平台负责运行时检测、仓库注册和配对链接；另提供受控的文献补全、数据集桥接和模型诊断 API |
| 论文详情 | `/papers/:id` | 内嵌 PDF 阅读；切换阅读状态、收藏、编辑元数据、编辑并保存阅读笔记；打开原文/下载 PDF/删除 |
| 实验列表 | `/runs` | 先选模型，再按数据集、日期、状态筛选；搜索覆盖名称、模型、数据集和备注；参数使用可折叠表单，可添加多个参数条件（同时满足）；表头可点击按正序/逆序排序，创建时间显示完整年月日时分秒；模型/数据集、备注分列显示，并支持多选显示列（本地记忆）；管理员可多选批量删除，确认弹窗 5 秒倒计时后按钮才可用 |
| 新建实验 | `/runs/new` | 先按类型筛选并选择模型，再多选该模型支持的数据集（每个数据集分别创建实验），然后选择已有或新建 split、动态参数、seed/重复次数、设备、stage/tags/notes |
| 实验详情 | `/runs/:id` | OA/AA/Kappa/Best epoch/耗时、资源开销（GPU 显存/利用率、CPU/内存峰值）、训练曲线、逐类精度、混淆矩阵、产物、日志、取消/重试/删除、对 PyTorch checkpoint 发起推理 |
| 实验组 | `/groups/:id` | 多 seed 聚合（mean/std/min/max）与各 run |
| 对比中心 | `/compare`、`/compare/:id` | 模型 → 实验记录 → 数据集/日期/参数筛选，选 2–8 个 run 对比指标、曲线、逐类精度、混淆矩阵、分类图和配置差异 |
| 我的账号 | `/account` | 当前用户资料：显示名称、修改密码 |
| 用户与权限 | `/users` | 仅管理员：账号列表、添加用户、角色/状态、重置密码 |
| 操作日志 | `/audit-logs` | 仅管理员：登录/退出、页面读取与写操作日志，按用户、方法、结果、时间筛选 |
| 系统设置 | `/settings` | 平台信息、API/路径、存储用量、同步模型库 |

## 典型工作流

### 1. 数据集

- 小数据量或零散文件：页面“数据集 → 上传数据集”，选择 `name`、可选 `slug` 和文件；也可以直接选择 `.zip` / `.tar.gz` 等压缩包，平台会先解压、去掉压缩包顶层的单一目录，再识别其中的 cube/GT。
- 批量本地数据：把数据集目录放在 `HISPLATFORM_DATASET_SOURCE_ROOT` 下，执行 `python scripts/ingest_all_datasets.py`，或页面“从源目录入库”。
- 每个目录会成为一个数据集；目录内自动识别 cube/GT；支持的文件后缀见架构文档。
- 原始数据已复制到项目内 `data/dataset/`（由 `HISPLATFORM_DATASET_SOURCE_ROOT` 指定，已 gitignore）；入库时文件被上传到对象存储，训练缓存放在 `var/cache`。外部原始数据集不会再被写入。
- 入库后检查数据集详情中的形状、类别数、标注像素、预览和 warning。GT 形状不匹配时会保留 warning，但可能影响训练，需要人工确认。

### 2. Split

在数据集详情页创建 split，或在新建实验页直接新建：

- **逐类固定数量**：适合 few-shot/每类 N 样本协议，例如每类 20 个训练样本；可指定每类验证/测试数量，测试留空表示剩余样本。
- **逐类比例**：适合按比例划分，例如 10% 训练、10% 验证、80% 测试。
- **手动每类**：逐类填写训练、验证、测试样本数；测试留空表示该类剩余样本；三类合计不能超过该类像素总数。
- **Reference Protocol**：当前覆盖 Botswana、KSC、PaviaU、WHU-Hi-LongKou；其他数据集没有内置协议。
- **预定义掩膜**：需要数据集中有 `Train{ N }`/`Test{ N }` 形式的掩膜文件。

没有独立验证集时，平台可以选择“用训练集作为验证集”，但会记录 `val_is_train=True`；训练选择模式会变为 `final`，不会拿测试集挑 epoch。

### 3. Run

新建实验：

1. 先选择模型，可按类型筛选（Transformer、Mamba、CNN、GCN、经典机器学习）；外部模型的可用数据集按 `supported_datasets` 过滤。
2. 勾选一个或多个该模型支持的数据集；每个数据集使用各自最新版本，提交时分别创建实验。
3. 选择已有 split，或新建 split（不选时后端按默认协议自动创建/复用：Botswana、KSC、PaviaU、WHU-Hi-LongKou 用 reference protocol，其余数据集用 10% 训练 / 10% 验证的逐类比例划分）。多数据集时支持自动、百分比和每类固定数量，已有划分/手动每类仅支持单数据集。
4. 调整模型结构参数；训练参数（epochs、batch size、lr、weight decay、scheduler、patience、label smoothing、patch size、PCA、AMP、test_every、map_after_train、deterministic）统一放在“4 · 实验设置”区，与 seed、设备、备注一起配置。
5. 设置基础 seed、重复次数、设备、stage、tags、notes。
6. 提交后 run 进入 `queued`，调度器按顺序执行，并在独立 tmux 会话中启动 runner；多 seed 自动创建实验组，多数据集会按数据集分别创建实验组。
7. 训练期间可以关闭浏览器或断开 SSH；tmux 会话继续运行。仪表盘“当前队列”可点击切换“调度队列”和“tmux 会话”，并显示对应用户。

运行中可查看实时日志和指标；可取消（先 SIGTERM，后 SIGKILL）；失败后可重试（创建新 run，保留 `parent_run_id`）；完成后可删除（删除对象和数据库记录）。

### 4. 对比

- 在“对比中心”选择最多 8 个已完成 run，或最多 4 个实验组。
- 查看 summary table、训练曲线、逐类精度热图、混淆矩阵、分类图和配置差异。
- 如果所选 run 的 split 指纹不同，会提示“指标不可直接横向比较”；数据集不同也会提示。
- 可保存对比，之后在 `/compare/:id` 打开；支持 JSON、CSV、Markdown 导出。

## 模型集成状态

### 原生模型（已实现）

| slug | 名称 | family | 输入 | 后端 | 状态 |
| --- | --- | --- | --- | --- | --- |
| `svm` | SVM (RBF) | Classical | 像素光谱 | scikit-learn | 训练可用；推理未接入 |
| `mlp` | MLP | Classical | 像素光谱 | PyTorch | 可用 |
| `cnn1d` | 1D-CNN | CNN | 像素光谱 | PyTorch | 可用 |
| `cnn2d` | 2D-CNN | CNN | patch（默认 PCA 30） | PyTorch | 可用 |
| `cnn3d` | 3D-CNN | CNN | patch3d（默认 PCA 30） | PyTorch | 可用 |
| `hybridsn` | HybridSN | CNN | patch3d（默认 PCA 30） | PyTorch | 可用 |

原生模型在应用启动时由 `sync_native_models()` 写入/更新 `models` 表；默认参数和参数 schema 来自 `training/native_models.py`，通用训练参数来自 `services/model_registry.py`。

### 外部模型（19 个适配器）

> 逐模型状态与能力矩阵见 [docs/model-matrix.md](docs/model-matrix.md)。

| slug | 模型 | 支持数据集 | 结果来源 | checkpoint | 分类图 |
| --- | --- | --- | --- | --- | --- |
| `cspt` | CSPT | 4 个统一数据集 | summary.json | 有 | 无 |
| `cspt2` | CSPT2 | 4 个统一数据集 | summary.json + npz | 无 | 无 |
| `wd_ssmamba` | WD-SSMamba | 6 个 | summary.json | 有 | 有 |
| `no_code_mscdm` / `bissformer` / `s2dbft` / `miefsl` / `plgcn` / `dbhgcn` | NoCode 复现 | 4 个统一数据集 | metrics.json | 有 | 无 |
| `dgfnet` | DGFNet | 4 个统一数据集 | summary.json | 有 | 有 |
| `ssefn` | SSEFN | 4 个统一数据集 | result.txt | 有 | 有 |
| `hgtfn` | HGTFN | 4 个统一数据集 | summary.json | 有 | 有 |
| `scmt` | SCMT | 4 个统一数据集 | recorder JSON | 无 | 有 |
| `cscanet` | CSCANet | 7 个 | report txt | 有 | 有 |
| `dbmgnet` | DBMGNet | 4 个统一数据集 | stdout/log | 有 | 无（训练模式） |
| `spectralformer` | SpectralFormer | 4 个统一数据集 | summary.txt | 无 | 有 |
| `ss_mamba` | SS-Mamba | 8 个 | `_end.txt` | 无 | 有 |
| `mamba_in_mamba` | Mamba-in-Mamba | 6 个 | stdout | 有 | 有 |
| `ieee_tgrs_gcn` | miniGCN | 4 个统一数据集 | metrics.json | TF ckpt | 有 |

- 模型库中的“源码 / 复现”标签由 `code_availability` 决定：`source` 表示论文或作者已公开官方源码，`reproduction` 表示没有公开源码、按论文复现。原生模型在 `training/native_models.py` 中声明，外部模型在适配器 YAML 中声明。
- 外部模型训练依赖各自仓库的 Python 环境（默认 `Mamba_test`）和入口；平台不修改外部源码，不把外部依赖安装进 `hsi-platform`。
- GCN 需要 TensorFlow 1.x 兼容环境（`$HOME/lab/.venvs/compare_tf`），当前 `doctor` 已通过；真实训练仍需单独 smoke。
- 外部模型的 checkpoint 推理目前不统一；平台只对原生 PyTorch 模型提供“从 checkpoint 生成分类图”，其余模型下载权重但不承诺重推理。
- 具体接入步骤见下一节。

## 模型资产与容器运行

### 模型资产

- 每个 `completed` 的训练 run 自动生成一个 `model_assets` 记录，绑定 best checkpoint（无 checkpoint 的模型允许为空）。
- 资产名称可编辑，run、checkpoint、指标和 split 指纹保持不变；同一 run 只允许一个资产。
- 有资产关联的 run 不能直接删除，需先删除资产；资产删除不会删除训练记录或权重文件。
- 页面：`/model-assets`，默认按基模型分组；展开后先列出代码变体，再列出实验记录（数据集/种子/参数）。页面支持按基模型、数据集、日期和关键词筛选。接口：`GET /api/model-assets/groups`、`GET/PATCH/DELETE /api/model-assets`，列表支持 `model_id`、`base_model`、`dataset_id`、`date_from`、`date_to`、`q` 过滤；历史数据仍保留 `stage` 字段供 API 查询。

### 容器化外部模型

外部模型的兼容性问题可通过 Docker 运行时隔离：

```bash
# 1) 构建镜像（会把本机 Mamba_test 环境 conda-pack 后放进镜像）
./scripts/build_model_image.sh

# 2) 在本地 .env 中切换运行时
HISPLATFORM_MODEL_RUNTIME=docker
HISPLATFORM_DOCKER_IMAGE=hsi-model-runner:cu118
HISPLATFORM_DOCKER_PYTHON=/opt/env/bin/python

# 3) 重启平台（脚本会自动用 sg docker 处理旧 shell 组）
./scripts/start.sh
```

本机已实际构建 `hsi-model-runner:cu118`（15.9GB），并在容器内验证 `torch 2.3.1+cu118 / CUDA True / 2 GPUs`；CSPT2 已通过 Docker 运行时完成 1 epoch 训练、结果解析和产物上传。当前 `.env` 使用 `HISPLATFORM_MODEL_RUNTIME=docker`；GCN 适配器显式 `runtime: host` 使用 TF venv。

- 运行时会用 `docker run --gpus all`，挂载平台根目录、`vendor/models/compare` 源码副本（只读）和 work/cache 目录；容器镜像只提供环境，模型代码来自平台副本。
- 镜像基于本地 `ubuntu:24.04` + conda-pack 的 `Mamba_test` 环境（避免构建时访问镜像仓库），CUDA 用户态库来自 conda 环境，NVIDIA runtime 注入驱动；GCN 的 TensorFlow 环境不在该镜像中，继续用 host。
- 本机 `lzj` 已加入 `docker` 组；旧 shell 可通过脚本自动 `sg docker` 或重新登录。Docker 根目录剩余空间较紧（约 12GB），如后续构建更多镜像，建议把 Docker data-root 迁到 `/data2` 或清理未使用镜像。
- 未启用 Docker 时保持 `HISPLATFORM_MODEL_RUNTIME=host`，沿用 `Mamba_test` 环境。

### 拖拽导入

- 数据集：在「数据集」页把文件拖到页面任意位置，松开后自动打开上传并入库。
- 模型包：在「模型库」→「导入模型包」中拖入 `.zip`，压缩包需含 `adapter.yaml`（或 `model.yaml`）和入口代码；平台会安全解压到 `var/model_packages/<slug>` 并登记适配器。自动生成清单的智能适配预留为 agent 扩展点。

### 历史实验结果导入

原研究目录中的实验结果可以批量导入平台，源目录只读：

```bash
# 先扫描，不写入；输出按模型/数据集统计和预计产物大小
python scripts/import_history.py --dry-run

# 写入数据库并把结果文件复制到 MinIO；可先小批量验证
python scripts/import_history.py --apply --limit 20
python scripts/import_history.py --apply
```

- 默认扫描 `../lab/Mamba_test`、`../lab/对比模型`、`../lab/对比结果`。
- 支持 `summary.json` 和 `metrics.json` 两种结果格式；自动识别模型、数据集、seed、OA/AA/Kappa、逐类指标和混淆矩阵。
- 默认排除 backup、legacy、smoke、probe、debug、worktree、scratch、demo 等目录。
- 结果文件、日志、分类图、混淆矩阵和 checkpoint 复制到 `runs/<id>/...`；有 checkpoint 的训练会生成模型资产。
- 每次导入用结果文件内容和路径生成 `[history:<key>]` 去重键，重复执行不会重复导入。
- 导入的 run 使用 `imported` 标签，可按模型/数据集/seed 参与对比。

## 用户与权限

- **首次访问**：如果 `users` 表为空，页面显示「创建管理员」；创建后自动登录。
- **角色**：
  - `admin`：用户管理、模型同步、所有创建/修改/删除操作；
  - `researcher`：创建数据集、模型包、实验和对比，不能管理用户；
  - `viewer`：只读；可以查看数据、实验、对比、模型和文献，不能提交写操作。
- **登录**：`POST /api/auth/login` 设置 HttpOnly Cookie；默认 7 天有效。
- **用户管理**：管理员从左下角团队菜单进入「用户与权限」独立页面，添加用户、调整角色、停用账号和重置密码；侧栏导航不单列入口。点击左下角头像直接进入「我的账号」。
- **实验室共享**：数据集和模型库对登录用户共享；实验记录显示创建者；所有写操作经过后端角色校验，不能仅靠隐藏按钮。
- **接口**：`/api/auth/*`、`/api/users` 为认证/用户接口；其余 `/api/*` 需要登录，`/api/health` 保持公开。
- 密码使用 PBKDF2-SHA256 加盐哈希，用户和会话分别存于 `users` / `user_sessions` 表；不在配置文件里保存明文密码。

## 项目边界与只读原则

- **原始数据只读**：外部数据集、模型仓库和历史结果目录只在复制/导入时读取；平台运行默认使用 `data/dataset` 和 `vendor/models/compare`，不写回、不修改原文件。
- **模型代码副本**：19 个外部模型源码复制到 `vendor/models/compare/`，适配器和容器只使用副本；后续适配修改只改副本。
- **结果落在项目内**：SQLite 在 `var/hsi.db`，MinIO 对象在 `var/minio-data/`，运行工作目录在 `var/work/`，缓存和日志在 `var/cache/`、`var/logs/`；这些目录都在项目内且已 gitignore。
- **历史结果复制而非引用**：历史实验的指标写入本项目数据库，结果文件、日志、分类图和 checkpoint 复制进本项目 MinIO；原结果目录保持不变。
- **容器只负责环境**：`hsi-model-runner:cu118` 镜像只提供 Python/CUDA 依赖，不包含也不修改原始模型仓库。

## 数据库与对象存储设计

### 数据库

- SQLite 文件：`var/hsi.db`；WAL 模式，外键开启。
- 42 张表，按 3NF 拆分：文件、数据集/版本/类别/文件关联、split/参数/逐类统计/划分预设、模型/参数/默认值/能力/属性、run/组/参数/标签/摘要/指标/逐类指标/混淆矩阵/产物/checkpoint/资源开销、论文库/标签/正文、用户/会话、对比/关联/选项、审计日志、agent 适配任务、平台设置。
- 数组和二进制不入库：数据库只保存对象键、SHA-256、大小、业务参数和指标。
- 完整表清单、字段和关系见 [docs/architecture.md](docs/architecture.md#5-数据库-3nf-设计)。

### 对象存储

默认 bucket：`hsi-platform`。主要 key：

```text
datasets/{dataset_slug}/v{version}/raw/{relative_path}
datasets/{dataset_slug}/v{version}/derived/preview_rgb.png
datasets/{dataset_slug}/v{version}/derived/gt.png
splits/{split_id}/split.npz
runs/{run_id}/checkpoints/{best.pt|last.pt|best.joblib}
runs/{run_id}/logs/train.log
runs/{run_id}/classification_map/classification_map.png
runs/{run_id}/classification_labels/classification_labels.npy
runs/{run_id}/confusion_matrix/confusion_matrix.json
runs/{run_id}/confusion_matrix_image/confusion_matrix.png
runs/{run_id}/history/history.jsonl
runs/{run_id}/config/config.json
runs/{run_id}/summary/summary.json
papers/{uuid}.pdf
```

本地回退时根目录为 `var/objects/`，key 结构相同。缓存/工作目录/日志的完整说明见 [docs/architecture.md](docs/architecture.md#6-对象存储布局)。

## 新增外部适配器

外部适配器是 `adapters/` 下的 YAML 文件（`*.yml` 或 `*.yaml`），平台启动或调用 `POST /api/models/sync` 时加载。最小示例（占位值，按实际仓库修改）：

```yaml
slug: example-net
name: ExampleNet
family: External
description: 外部 HSI 分类模型示例适配器
code_availability: reproduction         # source=论文/作者公开源码；reproduction=按论文复现
source_path: vendor/models/compare/ExampleNet   # 平台内源码副本；用 scripts/vendor_model_code.py 复制
entry: train.py
python_env: your-external-env           # 解析为 ~/miniconda3/envs/<env>/bin/python；也可改用 python: /path/to/python
supported_datasets: ["*"]               # 或 ["PaviaU", "KSC"]
dataset_flag: --dataset
data_root_flag: --data-root             # 外部仓库需要显式数据根时使用
seed_flag: --seed
split_seed_flag: --split-seed           # 可选：单独控制 split seed
split_seed_value: 42
device_flag: --device
device_mode: cuda_index                 # 或 name
output_flag: --output-dir
output_subdir: outputs
cwd_mode: sandbox                       # sandbox 或 repo
fixed_args: []
param_schema:
  - key: epochs
    label: Epochs
    type: int
    default: 100
    min: 1
    cli: --epochs
  - key: lr
    label: Learning rate
    type: float
    default: 0.001
    cli: --lr
result:
  glob: "**/result.json"
  scale: 100
  metrics:
    oa: ["oa", "OA"]
    aa: ["aa", "AA"]
    kappa: ["kappa", "Kappa"]
    per_class: ["per_class_accuracy"]
    support: ["support"]
    confusion: ["confusion_matrix"]
  best_epoch: ["best_epoch"]
artifacts:
  - glob: "**/*.pth"
    kind: checkpoint
  - glob: "**/classification_map.png"
    kind: classification_map
doctor:
  imports: ["torch", "numpy"]
```

接入步骤：

1. 在 `adapters/` 新建 YAML，填写 `slug`、`name`、`source_path`、`entry`；用 `python_env` 指定外部 conda 环境，或用 `python` 指定解释器。
2. 用 `param_schema` 声明参数；需要转成 CLI 的参数加 `cli`。`type` 支持 `int`、`float`、`bool`、`str`、`select`。
3. 用 `dataset_flag`、`data_root_flag`、`seed_flag`、`split_seed_flag`、`extra_seed_args`、`device_flag`、`output_flag`、`run_id_flag` 描述命令行约定；`device_mode=cuda_index` 时平台传入 GPU 索引，`name` 时传入 `cuda`/`cpu`；`split_seed_value` 控制 split seed。
4. 用 `result.glob` 和 `result.metrics` 描述结果 JSON 的路径和字段映射；`scale=100` 表示结果已是百分数，`scale=1` 表示 0–1。
5. 用 `artifacts[].glob` 收集图片、日志、checkpoint 等；`kind=checkpoint` 的产物会写入 `checkpoints` 表。
6. 在模型库页面点“同步模型库”，再对模型点“环境自检”（doctor）。检查 `models.status` 和 `status_detail`。
7. 新建实验时选择该模型；确认 `supported_datasets` 与目标数据集兼容。
8. 先跑一个小数据集/少 epoch 验证命令、日志解析、结果 JSON 和产物上传，再扩大实验。

注意事项：

- 外部仓库可能写死自己的输出目录；`runner_external.py` 会先搜索 `output_dir`，找不到再搜索仓库目录，但这只是兜底，适配器应尽量明确 `output_flag`。
- 外部模型的日志必须包含可解析的 epoch 行（如 `epoch 1 loss=... OA=...`）才能逐 epoch 入库；否则只能拿到最终结果。
- 外部模型的 Python 解释器路径属于环境相关配置；不要把带绝对路径的本地 YAML 提交到公开仓库，必要时使用仓库内相对路径或在本地维护不入库的适配器。
- 当前已有一批适配器 YAML，但尚未全部端到端验证；不能只凭 `doctor` 通过或模型显示 `ready` 就认为模型可用。应先用小数据/少 epoch 跑通一次完整 run。

## 测试与验证

已有 50 个 pytest 用例，覆盖统一 5 GB 上传上限、论文压缩包数量上限、入库（含 ZIP/TAR 数据集压缩包上传与多级目录解压）、split 指纹、原生训练、API、外部适配器、Docker 命令构造、模型包导入、论文库（压缩包、去重、分区/关键词筛选、内容/模糊搜索）和知识图谱/Obsidian 导出。已有验证包括：

- synthetic 数据集 → split → 原生 MLP 训练 → metrics/checkpoints/classification map → inference 全流程。
- API 端点响应（`/api/health`、数据集/模型/实验/对比接口）。
- 前端构建：`cd frontend && npm run build`（`tsc -b` + Vite）。
- Playwright UI 验收：`cd frontend && npm run ui-smoke`，检查所有页面、模型/数据集详情、对比结果、导入弹窗、移动端导航和横向溢出，截图与报告输出到 `var/ui-smoke/`。
- 数据库与 ORM 元数据一致性检查：`models.py` 的 `Base.metadata` 定义 42 张业务表，`init_db()` 会自动创建缺失的表。

常用检查命令：

```bash
# 后端语法/导入检查
python -m compileall -q backend/hsi_platform

# 前端构建与 UI 验收
cd frontend
npm run build
npm run ui-smoke   # 需要 API 已在 8010 运行

# API 健康检查（服务启动后）
curl -fsS http://127.0.0.1:8010/api/health
```

后续建议补充：

- 使用临时 SQLite + 本地对象存储的 pytest 集成测试（入库、split 指纹、run 生命周期、指标序列化、外部适配器 fake 仓库）。
- 适配器命令拼接、日志解析、结果 JSON 映射的单元测试。
- 前端关键页面的组件测试或端到端测试。
- 数据库迁移测试（引入 Alembic 后）。

## 故障排查

| 现象 | 排查方向 |
| --- | --- |
| 页面打不开 / 404 | 确认 `scripts/start.sh` 已启动，访问 8010；检查 `var/logs/api.log`；前端未构建时执行 `cd frontend && npm run build` |
| `/api` 请求失败 | 检查 API 是否监听 8010；确认 `.env` 与 `frontend/vite.config.ts` 端口一致 |
| MinIO 启动失败 | 查看 `var/logs/minio.log`；确认 9000/9001 未被占用；重新执行 `bash scripts/setup_minio.sh`；或设置 `HISPLATFORM_STORAGE_BACKEND=local` |
| 对象存储显示 `local-fallback` | MinIO 不可达，平台已回退到 `var/objects/`；修复 MinIO 后重启 API；此前写入本地对象的记录不会自动迁移 |
| 数据集入库失败 | 确认文件后缀受支持、目录非空、存在三维 cube；查看 warning；GT 形状不匹配时先修正数据 |
| 找不到 reference protocol | 当前只覆盖 Botswana、KSC、PaviaU、WHU-Hi-LongKou；其他数据集用固定数量/比例/预定义掩膜 |
| 训练启动后立即失败 | 查看 run 详情日志和 `var/logs/run_<id>.scheduler.log`；确认 split 非空、GT 存在、模型/数据集匹配 |
| SVM 推理失败 | 当前推理只实现 PyTorch checkpoint；SVM 的 joblib 推理尚未接入，改用 MLP/CNN 模型或等待后续实现 |
| CUDA OOM | 降低 `batch_size`、`patch_size`、PCA 维数；确认 `HISPLATFORM_MAX_CONCURRENT_RUNS=1`；在新建实验中选择空闲 GPU |
| SQLite `database is locked` | 避免多个 API/训练进程同时写；保持 WAL 和 busy timeout；必要时停止后重启 API；不要手改数据库 |
| 取消后状态不变 | tmux 模式下调度器 kill 会话，process 模式先 SIGTERM 后 SIGKILL；等待一个轮询周期；检查 `tmux ls` 是否还有会话 |
| 外部模型无法运行 | 检查 `adapters/` 下是否存在对应 YAML；确认 `source_path`/`entry`/`python_env`（或 `python`）正确；先运行模型详情页的 doctor；查看 run 的 `command.json` 和日志；当前主库已有完成和失败的外部 run，说明适配仍在逐个调试 |
| 前端修改后页面没变 | `start.sh` 会在源码比 dist 新时自动构建；也可手动 `cd frontend && npm run build` 后刷新 |
| `pip freeze` 出现 git 警告 | 仓库尚无初始 commit 时，editable 安装的 VCS 定位会告警；不影响运行。提交初始 commit 后可消除 |
| numpy 版本显示不一致 | 当前环境同时存在 `numpy-1.26.4.dist-info` 和 `numpy-2.2.6.dist-info`，运行时为 2.2.6，`pip list/freeze` 可能显示 1.26.4；见 `environment.txt` |

## 隐私、许可与数据合规

- **不要提交**：`.env`、真实 MinIO/数据库凭据、访问令牌、SSH 私钥、sudo 密码、数据集原文件、checkpoint、SQLite 数据库、MinIO 数据目录、`var/` 和 `data/tmp/`。这些路径已在 `.gitignore` 中排除。
- **本地凭据**：`.env.example` 中的 MinIO 访问键/密钥只是本地示例，非本地或共享环境必须替换；凭据只放在本地 `.env` 或环境变量中。
- **数据许可**：Indian Pines、PaviaU、KSC、Botswana、WHU-Hi、Houston 等数据集有各自的引用和许可要求；使用、再分发或发表前请遵守原始数据提供方条款。平台不附带数据集。
- **代码许可**：仓库当前没有声明开源许可证。对外发布前应补充 `LICENSE` 并确认所有依赖/外部仓库的许可兼容性。
- **第三方组件**：MinIO 二进制为 AGPLv3（见其上游许可）；PyTorch、scikit-learn、FastAPI、React、Vite 等遵循各自上游许可。不要把 MinIO 二进制或大数据文件提交到 Git。
- **外部仓库**：19 个对比模型的源码快照保存在 `vendor/models/compare/`，不包含数据集、权重和训练输出；适配器和容器运行时使用这些副本，原仓库保持只读且不被修改。源码和许可仍由各自上游项目负责，更新快照用 `python scripts/vendor_model_code.py --clean`。
- **论文 PDF**：模型文献的引用元数据在 `backend/hsi_platform/data/model_literature.json`；PDF 只复制到本地 `data/literature/`（已 gitignore），不随仓库分发，使用时请遵守论文版权。
- **隐私**：平台默认只监听 `127.0.0.1`，没有认证层；不要直接暴露到公网。实验日志可能包含本地路径，分享日志前先检查。

## 相关文档

- [架构设计（中文）](docs/architecture.md)：组件、数据流、42 张 3NF 表、对象存储布局、已知限制。
- [组会汇报材料](docs/report/组会汇报.md)：讲稿提纲、界面截图与五张图（架构图、数据流程图、泳道图、用例图、技术路线图）。
- [组会汇报幻灯片](docs/report/HISplatform-组会汇报.pptx)：53 页，16:9，正文取自汇报材料原文；附录 A 为 20 页界面导览（截图 + 操作步骤）。
- [环境快照](environment.txt)：conda 环境、Python/Node/MinIO 版本、关键包版本。
- [工作日志 001：平台骨架与后端核心](日志/001-平台骨架与后端核心.md)
- [工作日志 002：前端与交互](日志/002-前端与交互.md)
- [工作日志 003：数据库 3NF 重构](日志/003-数据库3NF重构.md)
- [工作日志 013：BoardUI 前端重构与部署](日志/013-BoardUI前端重构与部署.md)
- [English README](README.md)
