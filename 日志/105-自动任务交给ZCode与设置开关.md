# 105 · 自动任务交给 ZCode + DeepSeek，旧实现进设置，Orca 随平台启停

## 上一步是什么

`104-数据集上传支持压缩包` 之后，平台已能上传数据集压缩包，Orca Web 也能通过 `/orca/` 同源代理嵌入。用户要求：

- 文献上传自动填写、模型包自动适配、数据集桥接、不支持数据集自动改脚本，全部交给 agent；
- 原来的确定性实现保留，但放到设置里做开关；
- Orca 与平台一起启动、关闭；
- 自动任务用 ZCode 的 DeepSeek，成本低。

## 这一步做了什么

### 1. 平台设置表与 API

- 新增 `app_settings` 表：`key` UNIQUE、`value_text`、`value_type`、`updated_by`、`updated_at`，复用现有 `encode_value/decode_value`。
- `services/app_settings.py` 定义设置注册表和默认值：
  - `autopilot.literature_upload` / `model_import` / `dataset_bridge` / `dataset_script`：`agent|legacy|off`，默认 `agent`；
  - `autopilot.enabled` 总开关；
  - `autopilot.engine=zcode`、`autopilot.zcode_model`、`autopilot.zcode_mode`；
  - `autopilot.task_timeout_sec`；
  - `orca.autostart`、`orca.stop_with_platform`。
- `GET/PATCH /api/settings`，仅管理员；未知 key 返回 422。
- 设置页新增「智能体自动任务」区域：四项三态选择、ZCode 模型输入、Orca 启停开关、最近任务列表。

### 2. ZCode + DeepSeek 后台任务

- 新增 `services/agent/task_queue.py`：
  - `AgentTask` 扩展 `attempts/dedupe_key/claimed_at/started_at/finished_at`；
  - `AgentTaskWorker` 单例线程，claim `queued` 任务，调 ZCode，回写 `succeeded/failed`；
  - 任务目录 `var/work/agent/tasks/<id>/`，含 `spec.md`、`context.json`、`result.json`、`agent.log`；
  - 相同 `dedupe_key` 的活跃任务复用；
  - 数据集桥接任务返回 `needs_script` 时自动排队 `dataset_script`。
- 新增 `services/agent/zcode_runner.py`：
  - 默认使用 `/home/lzj/.zcode/server/bin/zcode`，可用 `HISPLATFORM_AGENT_ZCODE_BIN` 覆盖；
  - 命令 `zcode -p "Read and execute spec..." --cwd <repo> --json --mode yolo --locale zh-CN`；
  - 模型沿用 ZCode 的 DeepSeek 配置，`autopilot.zcode_model` 作为可选覆盖；
  - `result.json` 是权威结果；没有 result 时解析 ZCode `--json` 的 `response`；
  - 超时、进程组终止、平台关闭时取消当前 ZCode 进程。
- 实测 ZCode 无头调用：`--json` 返回单个 JSON 对象 `{sessionId, response, usage, ...}`，DeepSeek 正常响应。

### 3. 平台工具桥 `hsi-cli`

- 补上 `pyproject.toml` 已声明但不存在的 `backend/hsi_platform/cli.py`。
- 命令包括：
  - `overview` / `health`
  - `papers missing/context/enrich/apply`
  - `datasets list/compatibility/bridge`
  - `models list/analyze/doctor/sync`
  - `runs list/show`
  - `knowledge`
- ZCode worker 通过 `PYTHONPATH=backend python -m hsi_platform.cli ...` 调服务层，不直接写 SQLite。

### 4. 四条流程接入

- **文献上传**：
  - agent：保存/去重后入队，返回 `task_id`；压缩包/本地导入合并成一个批次任务；
  - legacy：原同步/后台补全；
  - off：不自动补全。
- **模型包**：
  - agent：仍保留 ZIP 校验、解压、注册和启发式 scaffold，再入队让 ZCode 完善 adapter、跑 doctor，成功后同步模型库；
  - legacy：只生成旧草稿；
  - off：无 adapter.yaml 时 422。
- **数据集桥接**：
  - 上传/批量入库后，agent 模式入队 `dataset_bridge`；ZCode 用 `datasets compatibility` 决策，再调 `datasets bridge` 执行确定性 MAT/NPY 生成；
  - legacy：保留手动 API；off：不自动处理。
- **不支持数据集改脚本**：
  - 桥接任务结果含 `needs_script` 时，自动排队 `dataset_script`，ZCode 读模型仓库、改 adapter/loader、跑 doctor；
  - 不自动启动训练。
- 运行校验：存在桥接清单时允许创建 run，避免 `_validate_model_dataset` 提前拦截。

### 5. Orca 与平台同生命周期

- 新增 `services/agent/orca_runtime.py`：
  - attach-first：已有 Orca 直接复用，平台退出不杀；
  - 没有 Orca 时按 `orca serve --bind 127.0.0.1 --pairing-address 127.0.0.1 --json` 启动；
  - state 文件记录 owned/pid/endpoint/runtime id，不含 pairing token；
  - 只停平台自己启动的实例；SIGTERM 进程组，超时 SIGKILL；
  - `/orca/` 代理使用动态 endpoint，不再硬编码 6768；
  - 拒绝 `/usr/bin/orca`（GNOME 屏幕阅读器），优先 `orca-ide`。
- `main.py` lifespan 启动 AgentTask worker 和 Orca；关闭时先停 worker/scheduler，再停 owned Orca。
- 设置页可开关 `orca.autostart` / `orca.stop_with_platform`。

## 为什么这么干

- 自动任务用 ZCode + DeepSeek，成本低；Orca 继续负责手动多 agent UI。
- Agent 不直接改数据库，通过 `hsi-cli` 调平台服务层，保留校验和 3NF 约束。
- 旧实现保留为 `legacy`，出问题时可一键回退；`off` 允许完全关闭。
- Orca attach-first 避免平台误杀用户手动启动的桌面端。

## 效果

- 44 → 45 个 pytest 全部通过；前端构建通过。
- 设置页四个开关、ZCode 模型、Orca 两个开关可见并可保存。
- fake ZCode 端到端：上传论文 → queued → worker → result.json → succeeded → 重试可再次入队。
- fake Orca 生命周期：owned 启动/停止、状态文件不含 pairing token 的测试通过。
- 真实 Orca：平台 attach 现有运行时，`/orca/` iframe 正常；真实 ZCode 无头调用返回 `response: OK`。

## 已知边界

- 模型包 agent 模式目前保留启发式 scaffold，再让 ZCode 完善；不是纯 agent 从零写 adapter。
- 数据集桥接的数值生成仍由平台执行，ZCode 负责兼容性判断和 alias/脚本决策。
- Orca owned 停止目前停 supervisor 进程组，daemon 的 nonce 级清理尚未做到 explorer 建议的完整程度。
- ZCode `--json` 是最终单个 JSON，不是流式事件；任务进度以 agent.log 和任务状态为准。
- 不是所有 agent 输出都强制校验；`result.json` 仍可能被伪造，后续可增加按 kind 的结果 schema 校验。

## 补充 · Orca 手动 ZCode 与后台 ZCode 分开

- 现象：Orca 终端里执行 `zcode --mode yolo` 报 `Unknown file extension ".ts"`。
- 定位：这是 ZCode 交互式 TUI 在当前 4.1.2 安装中的问题；同一个二进制用
  `zcode -p "..." --json --mode yolo` 正常工作（已验证 `response: OK`）。
- 处理：
  - 平台 Orca 手动 agent 列表过滤掉 `zcode`，只保留 Claude/Codex/OpenCode 等；
  - ZCode 仅由后台 AgentTask runner 用 `-p` 调用；
  - runner 清掉 `NODE_OPTIONS`/`TS_NODE_PROJECT` 并设置 `NODE_ENV=production`，避免 IDE 终端环境把打包入口当成 TypeScript 源码加载；
  - 设置页和 README 明确“ZCode 只用于后台任务”。

## 补充 · 修复 ZCode 交互式 TUI 的 .ts 加载问题

- 根因：ZCode 4.1.2 的 `@zcode/shared` package exports 指向 `src/*.ts`，交互式 TUI 走 Node 默认解析时无法加载 `.ts`；`-p` 无头模式不触发该路径，所以正常。
- 本机修复：在 `~/.local/share/zcode-tsx` 安装 `tsx`，把 `~/.local/bin/zcode` 包装为：
  - 设置 `NODE_OPTIONS=--import .../tsx/dist/loader.mjs`
  - 再 exec `~/.zcode/server/bin/zcode`
- 验证：
  - `zcode -p ... --json --mode yolo` 仍正常返回 `response: OK`；
  - `script -qec 'zcode --mode yolo'` 能进入交互式 TUI（不再报 .ts）。
- 平台后台 runner 仍直接调用绝对路径 `~/.zcode/server/bin/zcode` 并清理 NODE_OPTIONS，不依赖该 wrapper。
- 注意：wrapper 和 tsx 在用户目录，不在仓库；换机器需要重新安装。
