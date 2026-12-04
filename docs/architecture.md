# HISplatform 架构设计

本文档描述 HISplatform 的运行时组件、数据流、数据库 3NF 设计、对象存储布局和当前边界。文档中的路径均相对于仓库根目录；只有 `~/miniconda3`、`~/.hsi-platform` 这类用户目录使用 `~` 表示，不写死机器相关的绝对路径。

## 1. 目标与范围

HISplatform 是一个面向高光谱图像（HSI）分类实验的本地实验平台，目标是把“数据集入库 → 划分训练/验证/测试 → 训练或调用外部模型 → 记录指标与产物 → 多实验对比”串成可复现的流程。

当前版本（0.1.0）的范围：

- 数据集管理：扫描项目内 `data/dataset/` 或通过页面上传，自动识别 cube 与 ground truth（GT），保存元数据、类别统计和预览图；外部原始数据集只在复制时读取。
- 数据划分：逐类固定数量、逐类比例、论文 reference protocol、预定义 Train/Test 掩膜四种方式；split 以 `.npz` 保存到对象存储，并以指纹复用。
- 原生模型训练：SVM、MLP、1D-CNN、2D-CNN、3D-CNN、HybridSN；训练、指标、checkpoint、分类图由平台内置实现；PyTorch 模型另支持 checkpoint 推理，SVM 推理尚未接入。
- 外部模型适配框架：通过 `adapters/*.yml` 描述外部仓库的入口、参数、输出和结果解析方式，以子进程方式运行外部模型的 Python 环境。**`adapters/` 已有一批 YAML（CSPT/CSPT2、NoCode 系列等），external 模型已出现在注册表中；但截至本文档整理时，外部模型仍在逐个接入和调试：已有 external run 完成记录，也仍有失败记录，不能视为全部已完成能力。**
- 实验管理：单次实验、多 seed 实验组、排队调度、GPU 选择、取消/重试、逐 epoch 指标、日志、产物和对比导出。
- 存储分层：SQLite 保存元数据、索引和指标；MinIO（S3 API）保存数据集、split、checkpoint、分类图、日志等对象；本地磁盘保存可重建的缓存、工作目录和进程日志。

不在当前范围：用户登录与权限、多节点调度、在线服务化推理、自动超参搜索、数据库迁移框架（当前使用 SQLAlchemy `create_all`）。

## 2. 总览

```mermaid
flowchart LR
    U[浏览器] --> FE[React SPA<br/>frontend]
    FE -->|/api JSON| API[FastAPI<br/>backend/hsi_platform]
    API --> DB[(SQLite<br/>var/hsi.db)]
    API -->|S3 API| OBJ[(MinIO<br/>bucket: hsi-platform)]
    API --> Q[RunScheduler<br/>进程内线程]
    Q -->|spawn| RUN[runner 子进程<br/>python -m hsi_platform.runner]
    RUN --> NATIVE[原生训练/推理<br/>training/*]
    RUN --> EXT[外部适配器子进程<br/>services/runner_external.py]
    NATIVE --> OBJ
    EXT --> OBJ
    NATIVE --> DB
    EXT --> DB
    API -->|SSE/轮询| FE
```

关键设计取舍：

1. **元数据与对象分离**：数据库只保存可查询的元数据、参数、指标和对象键；数组、图片、checkpoint、日志本体放对象存储。这样 SQLite 保持轻量，数据集和模型产物不进入 Git。
2. **API 与训练进程分离**：API 进程只负责入队、查询和调度；每个 run 由独立子进程执行，训练崩溃不会拖垮 API，也便于取消和限制 GPU。
3. **原生与外部模型统一建模**：两类模型都进入 `models` 注册表，通过 `source_type` 区分；外部模型用 YAML 适配器描述命令行和结果格式，避免把外部仓库代码复制进平台。
4. **可复现优先**：split 有内容指纹；run 保存完整参数、split 指纹、随机种子、设备、选择模式和结果来源；多 seed 自动归组。
5. **本地优先**：默认只监听 `127.0.0.1`，MinIO、SQLite、conda 环境都在本机；没有引入额外的消息队列或数据库服务。

## 3. 运行时组件

### 3.1 前端

- 位置：`frontend`，React 19 + Vite 8 + TypeScript 7 + Tailwind CSS 4；组件使用 BoardUI 免费组件（源码位于 `frontend/components`，基于 React Aria Components），设计 token 在 `frontend/styles/globals.css`。
- 页面：`frontend/pages`；布局与页面框架：`frontend/src/layout/AppFrame.tsx`；图表和运行表格：`frontend/src/components`。
- 开发模式：Vite 端口 5174，`frontend/vite.config.ts` 将 `/api` 代理到 `http://127.0.0.1:8010`。
- 生产模式：`npm run build` 输出 `frontend/dist`；FastAPI 在 `main.py` 中挂载 `/assets`，其余非 `/api` 路径回退到 `index.html`，由同一个 8010 端口提供页面和 API。
- 数据请求：`frontend/lib/api.ts` 封装 REST 请求；运行中的 run 通过 `/api/runs/{id}/events` 的 Server-Sent Events 接收状态和日志增量。
- 验收：`frontend/scripts/ui-smoke.mjs` 使用 Playwright 检查页面、详情页、弹窗、移动端导航、console/page/request 错误和横向溢出。

### 3.2 FastAPI 应用

入口：`backend/hsi_platform/main.py`。

启动时（lifespan）：

1. `init_db()` 建立 SQLite 引擎并执行 `Base.metadata.create_all`。
2. 初始化对象存储；MinIO 不可用时回退到本地对象目录，并在系统信息中标记 `local-fallback`。
3. `sync_all_models()` 同步内置模型和 `adapters/` 下的外部适配器到 `models` 注册表。
4. 启动 `RunScheduler` 后台线程（默认开启）。

路由挂载：`system`、`datasets`、`models`、`runs`、`groups`、`comparisons`、`papers`、`knowledge`、`files`。API 文档在 `/api/docs`，健康检查在 `/api/health`。

默认配置来自 `backend/hsi_platform/config.py`，支持 `.env` 和 `HISPLATFORM_*` 环境变量。`scripts/start.sh` 会加载仓库根目录的 `.env`。当前本地 `.env` 使用 8010 端口；代码默认值是 8000，因此以 `.env` 为准。

### 3.3 数据库

- 默认 URL：`sqlite:///var/hsi.db`。
- 引擎参数：`check_same_thread=False`、30 秒连接超时、`pool_pre_ping`。
- 连接 PRAGMA：`foreign_keys=ON`、`journal_mode=WAL`、`busy_timeout=30000`、`synchronous=NORMAL`。
- 会话：`session_scope()` 负责提交/回滚；FastAPI 依赖 `get_db()` 负责关闭会话；训练进程通过 `_commit()` 对 SQLite 短暂 busy 做重试。

SQLite 适合单机、单写入者的本地实验平台。默认 `HISPLATFORM_MAX_CONCURRENT_RUNS=1`，避免多个训练进程同时写库造成锁竞争。

### 3.4 对象存储

`services/object_store.py` 定义统一接口，两个实现：

- `MinioObjectStore`：通过 boto3 访问 S3 兼容接口，默认 `127.0.0.1:9000`，bucket `hsi-platform`，path-style 寻址，S3v4 签名。启动时 `head_bucket`，不存在则 `create_bucket`。
- `LocalObjectStore`：把对象写到 `var/objects/`，用于 `HISPLATFORM_STORAGE_BACKEND=local` 或 MinIO 不可用时的回退。
- 对象写入返回 `key`、`sha256`、`size`、`content_type`；`files` 表保存这些索引信息。
- 读取通过 `GET /api/files/{file_id}` 流式返回，下载通过 `/api/files/{file_id}/download`。
- 论文库 PDF 写入 `papers/{uuid}.pdf`，`papers.file_id` 指向对应的 `files` 行；`data/literature/` 中的既有 PDF 可通过 `POST /api/papers/import-local` 导入对象存储。

### 3.5 调度器与 runner

`services/run_queue.py`：

- `RunScheduler` 是 API 进程内的守护线程，每 2 秒轮询一次（`wake()` 可提前唤醒）。
- 只取 `status=queued` 的最早 run；当前运行数达到 `max_concurrent_runs` 时不再启动新 run。
- 设备选择：`auto` 时读取 `nvidia-smi`，选择显存占用最少的 GPU，设置 `CUDA_VISIBLE_DEVICES`；`cpu` 强制 CPU；`cuda:N`/数字指定物理 GPU。
- 启动命令：`python -m hsi_platform.runner --run-id <id>`，工作目录为仓库根目录，进程组独立（`start_new_session=True`），便于整组取消。
- 取消：先 `SIGTERM`，8 秒后仍未退出则 `SIGKILL`；状态经过 `cancelling` 到 `cancelled`。
- 启动时 `_reconcile()`：对 `starting/running/cancelling` 但 pid 不存在的 run 标记为 `failed` 或 `cancelled`，避免僵尸状态。

`runner.py`：

- 打开 `var/work/run_<id>/train.log`，把 stdout/stderr 同时写入日志。
- 将 run 置为 `running`，记录 pid 和开始时间。
- 根据 `run.kind` 和模型 `source_type` 分派：
  - `kind=inference` → `training/inference.py`
  - 原生模型 → `training/trainer.py`
  - 外部模型 → `services/runner_external.py`
- 成功后置 `completed`，上传日志并记录耗时；异常时置 `failed` 或 `cancelled`，保存截断后的 traceback。

### 3.6 原生训练

`training/trainer.py`：

- 读取 `DatasetVersion`、`Split`、`ModelRegistry`，合并模型默认参数、run 的 model 段参数和 training 段参数。
- 从对象存储按需物化数据集到 `var/cache/datasets/v<version_id>/`，校验 SHA-256。
- 预处理：逐波段 min-max 归一化；可选 PCA（`pca_components`）；patch 模式使用 reflect padding，按坐标抽取 `[C, H, W]` patch；训练集做 dihedral（旋转/翻转）增强。
- 模型：`training/native_models.py` 中的 MLP、1D-CNN、2D-CNN、3D-CNN、HybridSN；SVM 走 scikit-learn 分支。
- 训练：AdamW、CrossEntropyLoss（可选 label smoothing）、cosine/step/none 调度、AMP（仅 CUDA）、早停。
- 模型选择：存在独立验证集时按验证 OA 选 best epoch；验证集与训练集相同（`val_is_train=True`）或没有验证集时，不按测试集选模型，使用最后一个 epoch，并在 `run_summaries.selection_mode` 中记录。
- 指标：OA、AA、Kappa（百分比）、逐类 accuracy/F1/support、混淆矩阵；每个 epoch 写 `run_metrics`，最终指标写 `run_metric_classes` 和 `run_confusion`。
- 产物：`best.pt`、`last.pt`（SVM 为 `best.joblib`）、`history.jsonl`、`config.json`、`summary.json`、`classification_map.png`、`classification_labels.npy`、`confusion_matrix.png/json`。
- 分类图默认只对 GT 标注像素预测，0 表示背景，类别编号从 1 开始显示。

`training/inference.py`：

- 只支持原生 PyTorch 模型 checkpoint；从对象存储下载 checkpoint，恢复模型结构、PCA 维数、patch size 和参数。SVM 的 joblib checkpoint 尚未接入推理。
- 对指定数据集版本做全场景（默认仅标注像素）预测，生成分类图、标签数组和指标；创建一个 `kind=inference` 的新 run，保留 `parent_run_id` 和 `checkpoint_id`。
- 训练 run 完成后由 `services/model_assets.py` 自动创建 `model_assets` 记录；资产绑定 best checkpoint，可重命名，不允许覆盖旧资产；有资产的 run 删除前需先删除资产。

### 3.7 外部模型适配器

`services/adapters.py` 负责：

- 读取 `adapters/*.yml`，解析 `AdapterSpec`。
- 校验参数类型、范围、choices；根据 `dataset_flag`、`data_root_flag`、`seed_flag`、`split_seed_flag`、`extra_seed_args`、`device_flag`、`output_flag`、`run_id_flag` 和参数 schema 的 `cli` 拼接命令。
- Python 解释器：优先 `python_env`（解析为 `~/miniconda3/envs/<env>/bin/python`），否则使用 `python` 字段或 PATH 中的 `python`。
- `source_path` 相对路径按仓库根目录解析；外部模型统一指向 `vendor/models/compare/<repo>` 源码副本（由 `scripts/vendor_model_code.py` 从原仓库复制，不含数据/权重/输出），原仓库保持只读。`cwd_mode=sandbox` 时在 run 工作目录执行，`repo` 时在仓库副本目录执行。
- 设置 `HSI_DATA_ROOT`、`PYTHONPATH`、`PYTHONNOUSERSITE=1`、`MPLBACKEND=Agg`、`OMP_NUM_THREADS`；`data_root_flag` 会把物化数据根传给外部仓库。
- 逐行解析日志中的 epoch/loss/OA/AA/Kappa，写入 `run_metrics`。
- 训练结束后按 `result.glob` 找结果 JSON，按 `result.metrics` 的路径和 `scale` 解析指标；按 `artifacts[].glob` 收集产物并上传；checkpoint 类型同时写 `checkpoints` 表。
- `doctor()` 检查入口文件、Python 解释器和可选 imports，结果写入 `models.status/status_detail`。
- 容器运行时：`HISPLATFORM_MODEL_RUNTIME=docker` 时，外部命令被包装为 `docker run --gpus all`，挂载平台根目录、外部仓库（只读）和 work/cache；镜像由 `scripts/build_model_image.sh` 基于本地 `ubuntu:24.04` + conda-pack 的 `Mamba_test` 环境构建；已在容器内验证 CUDA 可用。

当前 `adapters/` 有 19 个 YAML 适配器；上述框架支持 `python_env`、`data_root_flag`、`split_seed_flag`、`extra_seed_args`、`sandbox_links` 和 Docker 运行时。12 个代表性外部模型已完成真实 1 epoch smoke；其余模型已通过 doctor 和命令构造验证，但仍需逐模型真实训练。

### 3.8 AI 智能体（Orca Web 客户端）

- 平台不实现自己的 agent 运行时、路由或聊天 UI。Orca 是完整的 agent 开发环境，平台通过 `orca pair --json` 取得 Orca 自带的 `webClientUrl`，在「智能体」页用 iframe 嵌入。
- `services/agent/providers.py` 只做三件事：探测 Orca 二进制与运行时（`status` / `worktree current` / `agent installed`）、把当前仓库注册为 Orca 工作区（`repo add`）、生成带配对数据的 Orca Web URL（`pair --address`）。
- 会话、模型/CLI 路由（Claude、Codex、OpenCode 等）、工具调用、终端、worktree、权限、插件、自动化和移动端配对全部由 Orca 提供，平台不复制这些能力。
- 自动任务由 `services/agent/task_queue.py` + `zcode_runner.py` 执行：上传事件写入 `agent_tasks`，后台 worker 调 `zcode -p`（DeepSeek），agent 通过 `hsi-cli` 调平台服务层；设置页可按功能切回旧实现或关闭。
- Orca 作为手动智能体 UI 随平台启停；`services/agent/orca_runtime.py` attach-first，仅停止平台自己启动的实例。
- `api/orca_proxy.py` 把 Orca 的静态资源和 WebSocket 同源代理到 `/orca/`：页面 `GET /orca/web-index.html`，资源 `GET /orca/assets/*`，连接 `WS /orca/ws`。配对码中的 endpoint 会被改写为平台同源地址，因此远程访问只需转发平台端口。
- 平台仍提供受控的业务 API：`/api/agent/adapt/literature`、`/api/agent/adapt/paper/{id}`、`/api/agent/adapt/dataset`、`/api/agent/adapt/model`，以及 `GET /api/agent/health`。Orca 内的 agent 可以通过这些 API 补全文献、生成数据集桥接、诊断适配器。
- 安全边界：`GET /api/agent/orca/web` 仅对非 viewer 用户开放；配对 URL 等价于 Orca 的完整控制权，不能写入日志或仓库。Orca 自身仍按它的权限模型控制终端和文件。

## 4. 数据流

### 4.1 数据集入库

入口：

- 页面“数据集 → 从源目录入库”调用 `POST /api/datasets/ingest`。
- 页面“上传数据集”调用 `POST /api/datasets/upload`，文件先落到 `data/tmp/upload_<uuid>/`，入库后删除临时目录。
- 批量脚本 `scripts/ingest_all_datasets.py` 调用 `ingest_all()` 或 `ingest_dataset_dir()`。

流程：

1. 递归收集支持的后缀：`.mat`、`.npy`、`.npz`、`.tif`、`.tiff`、`.hdr`、`.img`、`.txt`、`.csv`、`.json`；跳过隐藏路径。
2. 读取候选数组：`.mat` 优先 scipy，失败后按 HDF5（MATLAB v7.3）读取；`.npy/.npz` 用 NumPy；`.tif/.tiff` 用 tifffile。
3. 自动识别 cube：三维数组，且最短边 ≥2、最长边 ≥16；按数组大小和名称评分（含 `gt/label/truth/class` 的降权，含 `corrected/image/cube/data` 的加权）。识别 GT：二维、整数或整数型浮点、唯一值数量在 2..512、非负。
4. 统一 cube 布局为 `[H, W, B]`；GT 形状与 cube 空间尺寸不一致时记录 warning，但仍允许入库。
5. 数据集 slug 优先使用内置目录 `backend/hsi_platform/catalog.py` 的规范名；未知数据集使用目录名 slugify。
6. 新版本号 = 当前最大版本 + 1；写入 `datasets`、`dataset_versions`、`dataset_classes`、`dataset_version_warnings`。
7. 原始文件上传到 `datasets/{slug}/v{n}/raw/{relative_path}`，并登记 `files` 与 `dataset_files`；角色包括 `cube`、`gt`、`cube_gt`、`split_mask`、`other`。
8. 生成 RGB 预览（按波段比例取三个波段并做 2%–98% 拉伸）和 GT 彩色预览，写入 `derived/`。
9. `metadata`（shape、bands、dtype、min/max/mean、类别统计、标注像素数）由 `dataset_versions` 的列和关联表表达；cube/GT 的数组键保存在 `dataset_files.array_key`，预览通过 `dataset_files.role` 和 `file_id` 定位。

补充：`.hdr`、`.img`、`.txt`、`.csv`、`.json` 目前只作为原始文件收集和上传，不参与 cube/GT 自动识别；真正解析的后缀是 `.mat`、`.npy`、`.npz`、`.tif`、`.tiff`。

### 4.2 Split

入口：`POST /api/dataset-versions/{version_id}/splits`，或新建实验时不指定 `split_id` 自动创建。

方法：

| 方法 | 说明 |
| --- | --- |
| `stratified_fixed_count`（默认） | 每类随机取 `train_count_per_class` 个训练样本；从剩余池按 `val_ratio` 分层抽验证集；其余为测试集。没有验证集且 `use_train_as_val=true` 时，验证集复制训练集并标记。 |
| `stratified_ratio` | 每类按 `train_ratio`、`val_ratio` 分层抽取，其余为测试集。 |
| `reference` | 读取 `backend/hsi_platform/data/reference_protocols.json` 的逐类 train/val/test 数量；当前覆盖 Botswana、KSC、PaviaU、WHU-Hi-LongKou。 |
| `predefined` | 从数据集中查找文件名包含 `train`/`test` 的 `.mat/.npy/.npz` 掩膜文件（优先匹配样本档位，如 `25`；找不到时回退到任意同名掩膜），读取为坐标和标签。`.txt/.csv` 目前不会作为预定义掩膜解析。 |

细节：

- 标签从 GT 的 1-based 类别号转换为 0-based 训练标签；0 为背景，不参与 split。
- 相同 `dataset_version_id` + 相同数组内容生成相同 SHA-256 指纹；`create_split_record()` 命中已有指纹时直接复用，不重复写对象。
- split 保存为压缩 `.npz`（`train_coords/train_labels/val_coords/val_labels/test_coords/test_labels/metadata`），对象键 `splits/{split_id}/split.npz`。
- `splits` 保存计数和指纹；`split_params` 保存方法、seed、比例、样本数等开放参数（`value_text` + `value_type`）；`split_class_stats` 保存逐类计数。
- 新建 run 未显式给 `split_id` 时，`_default_split_config()` 对 Botswana、KSC、PaviaU、WHU-Hi-LongKou 使用 `reference`，其他数据集使用 `ratio`（`train_ratio=0.1`、`val_ratio=0.1`、`seed=42`）。

### 4.3 Run 创建与调度

`POST /api/runs`（`RunCreate`）：

1. 校验 `dataset_version_id`、`model_id`。
2. 外部模型校验 `supported_datasets` 与适配器参数；原生模型不限制数据集。
3. 若给 `split_id`，校验 split 属于该版本；否则按配置创建或复用 split。
4. 合并模型默认参数和请求参数；原生模型把参数拆成 `model` 段和 `training` 段（`run_params.section`）。
5. `seeds` 默认是 `[seed, seed+1, ..., seed+repeats-1]`；多于 1 个 seed 时创建 `run_groups`，所有 run 共享 group。
6. 每个 run 初始 `status=queued`，写 `runs`、`run_params`、`run_tags`；提交后唤醒调度器。

状态机：

```text
queued -> starting -> running -> completed
                         |-> failed
                         |-> cancelling -> cancelled
queued -> cancelled（尚未启动时直接取消）
```

### 4.4 原生训练数据流

```text
SQLite: run/split/model 元数据
   -> 对象存储下载数据集到 var/cache/datasets/v<id>/
   -> 读取 cube + GT
   -> min-max 归一化 -> 可选 PCA
   -> patch/spectra 数据集 + DataLoader
   -> 训练循环（逐 epoch 写 run_metrics）
   -> best/last checkpoint、分类图、混淆矩阵
   -> 上传对象存储 + 写 artifacts/checkpoints/run_summaries
   -> run.status=completed
```

每个 epoch 的指标提交一次，前端可以通过轮询或 SSE 看到进度；训练日志实时写入 `var/work/run_<id>/train.log` 并流式返回。

### 4.5 外部模型数据流

```text
SQLite + 对象存储
   -> materialize_external_root(): 数据集下载到 var/cache/hsi_data/<dataset_slug>/
   -> 读取 adapters/*.yml，校验数据集兼容性
   -> 拼接命令（dataset/seed/device/output/run_id + 参数 CLI）
   -> 子进程运行外部仓库（独立 Python 环境）
   -> 解析日志 epoch 指标 -> run_metrics
   -> 解析 result JSON -> 最终指标
   -> 收集 artifacts/checkpoint -> files/artifacts/checkpoints
   -> run_summaries(metrics_source=external_adapter)
```

限制：外部模型的输出目录、日志格式、结果 JSON 路径都由适配器 YAML 约定；不同仓库差异较大，需要逐个适配和验证。当前已有 YAML 适配器，但还没有完成端到端验证的 external run。

### 4.6 推理

仅原生 PyTorch 模型（SVM 的 joblib 推理尚未接入）：

```text
已完成 run + checkpoint
   -> 下载 checkpoint
   -> 恢复模型结构、PCA、patch size
   -> 对目标数据集版本预测（默认仅 GT>0 像素）
   -> classification_labels.npy + classification_map.png + 指标
   -> 新 inference run（parent_run_id/checkpoint_id）
```

外部模型暂不支持从 checkpoint 发起推理；外部仓库若需要推理，应在适配器中作为独立入口另行设计。

### 4.7 对比与导出

`services/comparison.py`：

- 输入 run id 列表和/或 group id 列表，展开为 run 集合。
- 汇总每个 run 的最终指标、训练曲线、逐类精度、混淆矩阵、分类图 URL、配置差异。
- 若所选 run 的 split 指纹不同，给出“指标不可直接横向比较”的警告；数据集不同也给警告。
- 可保存为 `comparisons` + `comparison_runs`/`comparison_groups` + `comparison_options`。
- 导出 JSON、CSV、Markdown；CSV/Markdown 使用 `summary_table`。

### 4.8 前端更新

- 列表页使用 TanStack Query 缓存和失效；创建/删除后 invalidate 相关 query key。
- 运行中的 run：`EventSource` 订阅 `/api/runs/{id}/events`，接收 `status`、`log`、`done` 事件；同时每 4 秒轮询 run 详情作为兜底。
- 日志查看器从 SSE 增量追加，结束后调用 `/api/runs/{id}/logs` 拉取完整日志。

### 4.9 论文知识图谱与 Obsidian 导出

- `services/knowledge.py` 每次按论文、标签、作者、期刊、年份、分区和正文关键词构建图：
  - 作者从 `authors` 字段按逗号/分号/and 拆分；
  - 关键词从标题、摘要和正文前 1800 字符做 TF-IDF，过滤停用词和高频泛词，每篇取前 3 个；
  - 节点为 `paper/author/venue/tag/keyword/year/partition`，边为论文到实体的归属关系；
  - 后端只返回节点、边和统计；前端用 `d3-force` 在 Canvas 上做力导向布局，支持拖拽节点、关联跟随、平移/缩放和标签避让。
- 缓存键由数据库 URL、论文数量/最大 id/最大 `updated_at`、标签数量/最大 id 组成；论文增删改或标签变化后自动重建。
- 前端每 15 秒检查一次；知识图谱页支持类型筛选、缩放/拖拽、节点详情和实体索引。
- `GET /api/knowledge/obsidian` 把同一批实体关系导出为 Obsidian 兼容仓库：
  - `Papers/`、`Authors/`、`Venues/`、`Keywords/`、`Tags/`、`Years/`、`Partitions/`；
  - YAML frontmatter、`[[wikilink]]`、Obsidian 标签（`#论文库`、`#状态/...`、用户标签）；
  - `知识库.md` 和 `README.md` 提供入口和说明；不包含 PDF 附件。

## 5. 数据库 3NF 设计

### 5.1 设计原则

1. **一个实体一张表**：数据集、版本、类别、文件、split、模型、参数、run、指标、对比分别是独立实体，避免在单表里塞 JSON 数组或重复列。
2. **开放参数用类型化键值表**：split 参数、run 参数、模型默认值/能力/属性/选项使用 `key + value_text + value_type`，既保持 3NF（没有重复组），又能容纳不同模型的异构参数。
3. **关联表表达多对多**：`dataset_files`、`model_datasets`、`comparison_runs`、`comparison_groups` 都是关联实体，带唯一约束和位置列。
4. **外键 + 级联**：版本、split、run、artifact 等从属实体使用 `ON DELETE CASCADE`；可空的引用使用 `SET NULL`，保留历史 run 的可读性。
5. **唯一约束防重**：如 `(dataset_id, version)`、`(version_id, class_id)`、`(split_id, key)`、`(run_id, epoch, phase)`、`(comparison_id, run_id)`。
6. **数组不入库**：cube、GT、split 坐标、checkpoint、图片、日志都在对象存储；数据库只保存对象键、大小、SHA-256 和业务元数据。

边界说明：`splits.train_count/val_count/test_count`、`run_summaries`、`run_metrics` 中的汇总值属于为列表/曲线查询物化的摘要；其源数据分别是 split `.npz`、run 过程和指标行。它们不参与实体身份，重复计算可以从源数据重建。

### 5.2 表清单（42 张）

#### 文件与数据集

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `files` | 对象存储文件索引 | `id` PK；`sha256` 索引；`object_key` UNIQUE；`filename`、`content_type`、`size`、`created_at` |
| `datasets` | 数据集身份与展示信息 | `id` PK；`slug` UNIQUE；`name`、`description`、`source`、`builtin`、`default_patch_size`、`notes`、时间戳 |
| `dataset_versions` | 数据集版本及形状 | `id` PK；`dataset_id` FK；`version`；`height/width/bands`、`dtype`、`status`；UNIQUE(`dataset_id`,`version`) |
| `dataset_classes` | 版本内类别与像素数 | `id` PK；`version_id` FK；`class_id`、`name`、`pixel_count`；UNIQUE(`version_id`,`class_id`) |
| `dataset_version_warnings` | 入库警告（多值） | `id` PK；`version_id` FK；`message` |
| `dataset_files` | 版本与文件的关联及角色 | `id` PK；`version_id` FK；`file_id` FK；`role`、`relative_path`、`array_key`；UNIQUE(`version_id`,`relative_path`) |

#### Split

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `splits` | 一次划分 | `id` PK；`dataset_version_id` FK；`name`、`method`、`seed`、`train_count/val_count/test_count`、`fingerprint`、`file_id` FK、`created_at` |
| `split_params` | 划分参数（开放键值） | `id` PK；`split_id` FK；`key`、`value_text`、`value_type`；UNIQUE(`split_id`,`key`) |
| `split_class_stats` | 逐类划分计数 | `id` PK；`split_id` FK；`class_id`、`total_count/train_count/val_count/test_count`；UNIQUE(`split_id`,`class_id`) |

#### 模型注册表

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `models` | 模型代码实现、来源和状态 | `id` PK；`slug` UNIQUE；`name`、`family`、`base_model`（同一论文/基模型分组）、`variant_label`（第几次复现/代码变体说明）、`description`、`source_type`、`code_availability`（`source`=论文/作者公开源码，`reproduction`=按论文复现）、`source_path`、`entry`、`python_path`、`adapter_file`、`status`、`status_detail`、时间戳 |
| `model_datasets` | 模型支持的数据集模式 | `id` PK；`model_id` FK；`dataset_pattern`；UNIQUE(`model_id`,`dataset_pattern`) |
| `model_params` | 模型参数 schema | `id` PK；`model_id` FK；`key`、`label`、`type`、`default_text/default_type/default_number`、`min_value/max_value/step_value`、`help_text`、`cli_flag`、`applies_to`、`sort_order`；UNIQUE(`model_id`,`key`) |
| `model_param_choices` | 参数的枚举值 | `id` PK；`param_id` FK；`value`；UNIQUE(`param_id`,`value`) |
| `model_defaults` | 不在参数 schema 中的默认值 | `id` PK；`model_id` FK；`key`、`value_text`、`value_type`；UNIQUE(`model_id`,`key`) |
| `model_capabilities` | 能力标记（是否支持指标/分类图/checkpoint/推理等） | `id` PK；`model_id` FK；`key`、`value_text`、`value_type`；UNIQUE(`model_id`,`key`) |
| `model_attributes` | 其他模型元数据 | `id` PK；`model_id` FK；`key`、`value_text`、`value_type`；UNIQUE(`model_id`,`key`) |

#### 实验与指标

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `run_groups` | 多 seed 实验组 | `id` PK；`name`、`dataset_version_id` FK、`model_id` FK、`stage`、`notes`、`created_at` |
| `runs` | 一次训练或推理 | `id` PK；`name`、`kind`、`group_id` FK、`parent_run_id` 自引用、`dataset_version_id` FK、`split_id` FK、`model_id` FK、`checkpoint_id`、`seed`、`device`、`status`、`stage`、`notes`、`error`、`pid`、`cancel_requested`、`duration_sec`、`best_epoch`、时间戳；索引(`status`,`created_at`)、(`dataset_version_id`,`model_id`) |
| `run_params` | run 的模型/训练参数 | `id` PK；`run_id` FK；`section`、`key`、`value_text`、`value_type`；UNIQUE(`run_id`,`section`,`key`) |
| `run_tags` | run 标签（多值） | `id` PK；`run_id` FK；`tag`；UNIQUE(`run_id`,`tag`) |
| `run_summaries` | run 结果摘要（1:1） | `run_id` PK/FK；`epochs_ran`、`selection_mode`、`val_is_train`、`model_kind`、`metrics_source`、`result_file` |
| `run_metrics` | 逐 epoch/阶段的总体指标 | `id` PK；`run_id` FK；`epoch`、`phase`、`loss`、`oa`、`aa`、`kappa`、`lr`、`created_at`；UNIQUE(`run_id`,`epoch`,`phase`) |
| `run_metric_classes` | 某条指标的逐类指标 | `id` PK；`metric_id` FK；`class_id`、`accuracy`、`f1`、`support`；UNIQUE(`metric_id`,`class_id`) |
| `run_confusion` | 混淆矩阵的非零元素 | `id` PK；`run_id` FK；`epoch`、`phase`、`true_class`、`pred_class`、`count`；UNIQUE(`run_id`,`epoch`,`phase`,`true_class`,`pred_class`) |
| `artifacts` | run 的普通产物 | `id` PK；`run_id` FK；`file_id` FK；`kind`、`name`、`created_at` |
| `checkpoints` | run 的模型权重 | `id` PK；`run_id` FK；`file_id` FK；`epoch`、`is_best`、`created_at` |
| `model_assets` | 每次训练产出的不可变模型资产 | `id` PK；`name`、`notes`；`run_id` FK UNIQUE（RESTRICT）；`checkpoint_id` FK（RESTRICT，可为空）；`model_id`/`dataset_version_id` FK；时间戳 |
| `run_resources` | 单次 run 的资源开销 | `run_id` PK/FK；`gpu_index`、`gpu_memory_peak_mb`、`gpu_memory_avg_mb`、`gpu_util_avg/max`、`cpu_peak_percent`、`ram_peak_mb`、`samples`、`scope`、`created_at` |

#### 划分预设

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `split_presets` | 可复用的划分配置 | `id` PK；`name` UNIQUE；`scope`、`method`、`dataset_slug`、`model_id`、`builtin`、`seed`、比例/每类数量、`created_by`、`created_at` |
| `split_preset_classes` | 手动每类预设的逐类计数 | `id` PK；`preset_id` FK；`class_id`、`split`、`count`；UNIQUE(`preset_id`,`class_id`,`split`) |

#### 论文库

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `papers` | 论文元数据与阅读状态 | `id` PK；`title`、`authors`、`venue`、`year`、`doi`、`url`、`abstract`、`notes`；`status`（`unread`/`reading`/`read`）、`favorite`、`partition`（中科院分区/会议/预印本）；`file_id` FK files、`owner_id` FK users（SET NULL）；时间戳 |
| `paper_tags` | 论文标签（多值） | `id` PK；`paper_id` FK CASCADE；`name`；UNIQUE(`paper_id`,`name`) |
| `paper_contents` | PDF 正文全文（1:1） | `paper_id` PK/FK CASCADE；`content`（最多 30 万字符）、`char_count`、`text_hash`（规范化正文 SHA-256，用于识别不同字节但正文相同的文件）、`extracted_at`；用于全文检索和去重，不进入列表查询 |

#### 用户与会话

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `users` | 平台账号、角色和密码哈希 | `id` PK；`username` UNIQUE；`display_name`、`password_hash`、`role`、`is_active`、`created_at`、`last_login_at` |
| `user_sessions` | 登录会话 | `id` PK；`user_id` FK；`token_hash` UNIQUE；`created_at`、`expires_at`、`last_seen_at` |

#### 对比与审计

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `comparisons` | 一次保存的对比 | `id` PK；`name`、`notes`、`created_at` |
| `comparison_runs` | 对比与 run 的关联及顺序 | `id` PK；`comparison_id` FK；`run_id` FK；`position`；UNIQUE(`comparison_id`,`run_id`) |
| `comparison_groups` | 对比与实验组的关联及顺序 | `id` PK；`comparison_id` FK；`group_id` FK；`position`；UNIQUE(`comparison_id`,`group_id`) |
| `comparison_options` | 对比选项（开放键值） | `id` PK；`comparison_id` FK；`key`、`value_text`、`value_type`；UNIQUE(`comparison_id`,`key`) |
| `audit_events` | 用户操作审计日志 | `id` PK；`kind`；`actor_id` FK users SET NULL、`actor_username`/`actor_role` 快照；`method`、`path`、`status_code`、`ip_address`、`user_agent`、`duration_ms`；`entity_type`、`entity_id`、`message`、`detail`、`created_at`；索引 created_at/actor/method。 |

#### Agent 适配任务

| 表 | 作用 | 关键字段与约束 |
| --- | --- | --- |
| `app_settings` | 平台级自动任务/Orca 设置 | `id` PK；`key` UNIQUE；`value_text`、`value_type`、`updated_by` FK、`updated_at` |
| `agent_tasks` | 平台执行的文献/数据集/模型适配任务 | `id` PK；`kind`、`target_type`、`target_id`、`title`、`status`、`input_json`、`plan_json`、`result_json`、`error`、`created_by` FK、时间戳 |

### 5.3 关系摘要

```text
datasets 1---N dataset_versions 1---N dataset_classes
                                 1---N dataset_version_warnings
                                 1---N dataset_files N---1 files
                                 1---N splits 1---N split_params
                                               1---N split_class_stats
split_presets 1---N split_preset_classes
               N---1 models / users（model_id、created_by，可空）
models 1---N model_datasets
       1---N model_params 1---N model_param_choices
       1---N model_defaults / model_capabilities / model_attributes
run_groups 1---N runs
runs 1---N run_params / run_tags / run_metrics / run_confusion / artifacts / checkpoints
runs 1---1 run_summaries
runs 1---1 run_resources
users 1---N user_sessions
users 1---N datasets / runs / papers（owner_id，可为空）
papers 1---N paper_tags
papers 1---1 paper_contents
runs 1---1 model_assets（训练 run 完成后自动生成；有资产的 run 不能直接删除）
run_metrics 1---N run_metric_classes
comparisons 1---N comparison_runs N---1 runs
            1---N comparison_groups N---1 run_groups
            1---N comparison_options
files 1---N dataset_files / splits / artifacts / checkpoints / papers
```

### 5.4 索引与完整性

- 外键全部由 SQLite `PRAGMA foreign_keys=ON` 强制。
- 常用查询列有索引：`runs.status`、`runs.created_at`、`runs.dataset_version_id`、`runs.model_id`、`splits.fingerprint`、`files.sha256`、`files.object_key` 等。
- 复合唯一约束防止重复登记和重复指标。
- `runs.checkpoint_id` 是软引用（整数，没有数据库级 FK），推理接口在服务层校验 checkpoint 属于该 run；这样避免 `runs` 与 `checkpoints` 的循环外键。
- `model_assets.run_id` 是 UNIQUE + RESTRICT：一次训练最多一个模型资产，删除训练前必须先删除资产；资产只重命名，不覆盖旧 checkpoint。

## 6. 对象存储布局

bucket 由 `HISPLATFORM_MINIO_BUCKET` 指定，默认 `hsi-platform`。key 使用正斜杠，不含前导 `/`。

```text
{ bucket }/
├── datasets/{dataset_slug}/v{version}/
│   ├── raw/{relative_path}                 # 原始 .mat/.npy/.npz/.tif/... 文件
│   └── derived/
│       ├── preview_rgb.png                 # RGB 预览
│       └── gt.png                          # GT 彩色预览（有 GT 时）
├── splits/{split_id}/split.npz             # train/val/test 坐标、标签、元数据
└── runs/{run_id}/
    ├── checkpoints/
    │   ├── best.pt                         # 原生 torch 最优权重
    │   ├── last.pt                         # 原生 torch 最后权重
    │   └── best.joblib                     # 原生 SVM 模型
    ├── history/history.jsonl               # 逐 epoch 训练历史
    ├── config/config.json                  # run 配置快照
    ├── summary/summary.json                # 结果摘要
    ├── logs/train.log                      # 训练/推理日志
    ├── classification_map/classification_map.png
    ├── classification_labels/classification_labels.npy
    ├── confusion_matrix_image/confusion_matrix.png
    ├── confusion_matrix/confusion_matrix.json
    ├── result_json/{name}.json              # 外部适配器结果 JSON
    ├── metrics_json/summary_metrics.json    # 推理指标（可选）
    └── log/train.log                        # 外部适配器上传的日志（kind=log；原生另有 logs/train.log）
```

说明：

- 原生训练上传的 artifact `kind` 与上表目录名一致；外部适配器的 `kind` 由适配器 YAML 的 `artifacts[].kind` 决定。
- 所有对象在 `files` 表中有记录（`object_key` 唯一），`dataset_files`、`artifacts`、`checkpoints`、`splits.file_id` 通过 `file_id` 引用。
- 使用本地对象存储时，根目录为 `var/objects/`，key 结构完全相同。
- 删除数据集/run 时，服务层先删除对象，再由数据库级联删除关联行；`files` 表当前不会因级联自动清理，可能留下孤儿记录（见第 10 节）。

### 6.1 本地缓存、工作目录与日志

| 路径 | 内容 | 是否可重建 |
| --- | --- | --- |
| `var/hsi.db` | SQLite 主库（含 WAL/SHM） | 否，需备份 |
| `var/cache/datasets/v{version_id}/` | 从对象存储物化的数据集文件，含 `.materialized.json` 校验标记 | 是 |
| `var/cache/hsi_data/{dataset_slug}/` | 外部模型使用的 `HSI_DATA_ROOT/<slug>` 数据副本 | 是 |
| `var/work/run_{run_id}/` | 训练工作目录：日志、checkpoint、图表、`command.json`、`outputs/` | 部分（产物已上传，但工作目录便于排查） |
| `var/logs/run_{run_id}.scheduler.log` | 调度器捕获的 runner 标准输出/错误 | 是 |
| `var/logs/api.log` | `scripts/start.sh` 启动的 API 日志 | 是 |
| `var/logs/minio.log` | MinIO 日志 | 是 |
| `var/bin/minio` | MinIO 二进制 | 是（可用 `scripts/setup_minio.sh` 重新下载） |
| `var/minio-data/` | MinIO 数据目录 | 项目内，已 gitignore；由 `HISPLATFORM_MINIO_DATA_DIR` 覆盖 |
| `var/api.pid`、`var/minio.pid` | 进程 pid 文件 | 是 |
| `data/tmp/` | 上传临时目录 | 是 |
| `data/cache/` | 预留数据缓存 | 是 |

## 7. API 概览

所有业务接口以 `/api` 为前缀。详细 schema 以 `/api/docs` 为准。

| 分组 | 端点 |
| --- | --- |
| 系统 | `GET /api/health`、`GET /api/system`、`GET /api/gpus`、`GET /api/storage`、`GET /api/meta/training-schema`、`GET /api/dashboard` |
| 数据集 | `GET /api/datasets`、`POST /api/datasets/ingest`、`POST /api/datasets/upload`、`GET/PATCH /api/datasets/{id}`、`DELETE /api/datasets/{id}`（仅管理员）、`GET /api/datasets/{id}/versions`、`GET /api/dataset-versions/{id}`、`GET /api/dataset-versions/{id}/files`、`GET/POST /api/dataset-versions/{id}/splits`、`DELETE /api/splits/{id}` |
| 模型 | `GET /api/models`、`POST /api/models/sync`、`GET /api/models/{id}`、`DELETE /api/models/{id}`（仅管理员，软删除）、`POST /api/models/{id}/doctor` |
| 模型资产 | `GET /api/model-assets`、`GET /api/model-assets/groups`、`PATCH /api/model-assets/{id}`、`DELETE /api/model-assets/{id}`（仅管理员） |
| 实验 | `GET/POST /api/runs`、`GET /api/runs/{id}`、`GET /api/runs/{id}/metrics`、`POST /api/runs/{id}/cancel`、`POST /api/runs/{id}/retry`、`DELETE /api/runs/{id}`、`POST /api/runs/batch-delete`（删除接口仅管理员）、`GET /api/runs/{id}/logs`、`GET /api/runs/{id}/events`、`POST /api/runs/{id}/inference` |
| 实验组 | `GET /api/groups`、`GET/DELETE /api/groups/{id}` |
| 对比 | `GET/POST /api/comparisons`、`POST /api/comparisons/preview`、`GET /api/comparisons/{id}`、`GET /api/comparisons/{id}/export`、`DELETE /api/comparisons/{id}` |
| 论文库 | `GET /api/papers`、`POST /api/papers/upload`、`POST /api/papers/inspect`、`POST /api/papers/upload-archive`、`POST /api/papers/import-local`、`GET /api/papers/duplicates`、`GET/PATCH/DELETE /api/papers/{id}` |
| 知识库 | `GET /api/knowledge/graph`、`GET /api/knowledge/obsidian` |
| 文件 | `GET /api/files/{id}`、`GET /api/files/{id}/download`、`GET /api/files/{id}/meta` |
| 审计 | `GET /api/audit-logs`（仅管理员，支持用户/方法/结果/日期/关键词筛选） |

## 8. 一致性与失败恢复

- **run 状态**：调度器在启动时和空闲时检查 pid；进程消失且超过约 4 秒未更新，标记为 `failed`（或 `cancelled`）。
- **取消**：`cancel_requested` 是持久化标志；runner 在启动前和结束后检查；调度器对进程组发信号，避免只杀父进程。
- **SQLite busy**：训练进程写指标时使用重试提交；busy timeout 30 秒；WAL 允许读写并发，但仍是单写者。
- **对象与数据库一致性**：先写对象、再登记 `files`；训练失败时已上传的 artifact 可能保留，run 的 `error` 记录失败原因。没有跨存储事务。
- **split 复用**：指纹由版本 id 和数组内容决定；相同指纹直接复用，避免重复 split 和重复对象。
- **checkpoint 选择**：存在独立验证集时按验证 OA 选 best；没有独立验证集时记录 `val_is_train`，不按测试集选择模型，避免测试集泄漏。

## 9. 部署与运行边界

- 默认 API 绑定 `127.0.0.1:8010`（由 `.env` 指定；代码默认 8000）。这是本地实验平台，没有认证/授权层，不应直接暴露到公网。
- `scripts/start.sh` 会启动 MinIO、按需构建前端、启动 uvicorn 并等待 `/api/health`。
- `scripts/stop.sh` 停止 API 和 MinIO。
- `scripts/dev.sh` 用于开发：启动 Vite 5174 和 uvicorn 8010；Vite 代理同样指向 8010。
- `scripts/setup_env.sh` 通过克隆本机已有的 `HIS_test` conda 环境创建 `hsi-platform`；没有该环境时需要手动创建并安装依赖。
- 外部模型使用各自的 Python 环境；平台只负责拼命令和收集结果，不把外部仓库依赖安装进 `hsi-platform`。

## 10. 已知限制与后续演进

1. **外部适配器未全部完成**：`adapters/` 已有一批 YAML，external 模型已注册；截至本文档整理时已有 external run 完成记录，也仍有失败记录。`runner_external.py` 和 `adapters.py` 框架已就绪，仍需逐个仓库验证命令、日志、结果和产物。不能把“外部模型已注册/已有单个 run 完成”当作全部适配已完成。
2. **自动化测试覆盖有限**：已有 10 个 pytest 用例覆盖入库、split 指纹、原生训练、API、fake 外部适配器、Docker 命令构造和模型包导入；前端已有 Playwright 页面 smoke，但表单提交/拖拽上传等交互仍需更完整的 E2E。
3. **开发端口**：`scripts/dev.sh`、`frontend/vite.config.ts` 和 `.env` 均使用 8010；修改端口时需三处同步。
4. **前端构建缓存**：`scripts/start.sh` 只在 `frontend/dist/index.html` 不存在时构建；修改前端源码后需要手动 `npm run build`。
5. **`files` 孤儿记录**：删除 run/dataset 时服务层删除对象并级联删除关联表，但 `files` 行不会自动删除，长期使用可能需要清理任务。
6. **审计日志范围**：记录登录/退出、页面数据读取（GET）和写操作（POST/PUT/PATCH/DELETE）；同一用户对同一路径/查询的 GET 在 5 分钟内合并，避免 dashboard/日志轮询淹没操作记录。SSE 事件流和健康检查不记录。
7. **`runs.checkpoint_id` 无 FK**：软引用由推理接口校验；如果未来需要数据库级完整性，可改为可延迟外键或独立关联表。
8. **推理仅原生 PyTorch 模型**：SVM 的 joblib checkpoint 还没有推理分支；外部模型 checkpoint 的加载/推理也没有统一约定。
9. **无迁移框架**：当前依赖 `Base.metadata.create_all`；schema 演进需要自行处理，生产化前建议引入 Alembic。
10. **单机调度**：调度器是 API 进程内线程，SQLite 单写者；多节点/多用户场景需要外部队列和 PostgreSQL 等。
11. **环境元数据不一致**：当前 `hsi-platform` 环境同时存在 `numpy-1.26.4.dist-info` 和 `numpy-2.2.6.dist-info`，运行时 `import numpy` 为 2.2.6，但 `pip list/freeze` 报告 1.26.4；详见 `environment.txt` 的说明。
12. **`dataset_ingest.py` 类型注解**：`file_records: dict[Path, FileRecord]` 使用了未在该模块导入的 `FileRecord`；由于 `from __future__ import annotations`，运行时不受影响，但静态检查会报未定义名称。
13. **能力标记与实际推理不一致**：`sync_native_models()` 给所有原生模型写入 `inference=True`，但 `training/inference.py` 只实现 PyTorch checkpoint 分支；SVM 的 joblib checkpoint 会在 `torch.load` 处失败。使用 SVM 时不能仅凭 `model_capabilities.inference` 判断推理可用。
14. **外部模型取消可能不彻底**：`runner_external.py` 用 `start_new_session=True` 启动外部进程，形成独立进程组；调度器按 runner 的进程组发 SIGTERM/SIGKILL 时不一定能覆盖外部子进程。接入外部模型后需要验证取消行为，必要时记录并管理外部进程组。
