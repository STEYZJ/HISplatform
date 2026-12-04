# 103 · AI 智能体：Orca 整包嵌入与自动适配

## 上一步是什么

上一阶段完成了论文库与知识图谱：论文上传/去重/检索、知识图谱可视化、关键词与实体索引、Obsidian 导出。`100-论文库关键词搜索与筛选` 之后，平台已经具备数据集、模型、实验、论文库和知识库，但缺少一个能跨模块操作这些对象的智能入口，也没有把“新上传的数据集/模型/文献适配进平台”的流程自动化。

## 这一步做了什么

### 1. 先走过一次弯路（已删除）

最初实现了一套自建的 agent 模块：`providers.py` 手写 Claude/Codex/ZCode/OpenCode 命令与 JSONL 解析，`runtime.py` 手写 OpenAI function calling 循环，`tools.py` 手写 16 个工具 schema，`manager.py` 手写后台线程与 SSE，前端又手写会话列表、消息气泡、工具卡片和输入框。

用户指出“用别人成熟的模块，不要自己写了”，并给出 <https://orca.dev/download>。随后确认 Orca 本身就是完整的 agent 开发环境，且自带 Web 客户端，因此上述自建运行时、路由器、工具循环和聊天 UI 全部删除，改为直接嵌入 Orca。

### 2. 当前方案：整包嵌入 Orca 的 Web 客户端

- `orca pair --json` 会返回 `webClientUrl`，例如：
  `http://127.0.0.1:6768/web-index.html#pairing=orca%3A%2F%2Fpair%3Fcode=...`
- 平台后端 `services/agent/providers.py` 只做三件事：
  1. 探测 Orca 二进制、运行时和工作区（`status` / `worktree current` / `agent installed`）；
  2. 把当前仓库注册为 Orca 工作区（`repo add`）；
  3. 生成带配对数据的 Orca Web URL（`pair --address`）。
- 前端「智能体」页用 iframe 加载该 URL，并显示 Orca 版本、工作区、可用 agent 和“新窗口打开/刷新/接入/启动”操作。
- 会话、模型/CLI 路由、工具调用、终端、worktree、权限、插件、自动化、移动端配对全部由 Orca 提供，平台不复制。
- Orca 可用 agent 以 `orca agent installed` 为准；本机为 `claude, claude-agent-teams, codex, opencode, opencode2`。

### 3. 平台只保留业务适配 API

Orca 内的 agent 可以调用平台受控接口完成高光谱实验平台特有的工作：

- `POST /api/agent/adapt/literature`：批量补全缺失文献元数据。
- `POST /api/agent/adapt/paper/{paper_id}`：PDF + Crossref/arXiv 补全单篇文献，只填空字段。
- `POST /api/agent/adapt/dataset`：分析数据集对全部外部模型适配器的兼容性，或生成 `data/gt` 键的 MAT/NPY 桥接。
- `POST /api/agent/adapt/model`：诊断模型适配器的指标、产物、曲线、doctor 缺口。
- `GET /api/agent/health`：平台体检。
- `GET /api/agent/tasks`：适配任务历史（`agent_tasks` 表）。

模型包导入仍保留自动适配：没有 `adapter.yaml` 时，平台扫描入口、argparse 参数、README 和输出格式，生成带置信度、警告和 `needs_review=true` 的草稿适配器。

### 4. 安全与权限

- `GET /api/agent/orca/web` 对 viewer 返回 403；只有 admin/researcher 能拿到配对 URL。
- 配对 URL 等价于 Orca 的完整控制权，平台不写日志、不落库；只通过当前请求返回给浏览器。
- Orca 自身继续按它的权限模型控制终端、文件和 agent。
- 仓库不包含 Orca AppImage（268 MB）或任何配对 token。

### 5. 清理与验证

- 删除：`services/agent/manager.py`、`runtime.py`、`tools.py`、`prompts.py`，以及前端的自定义 agent 会话/消息/输入组件。
- 删除：`agent_sessions`、`agent_messages` 两张表；只保留 `agent_tasks`。
- 测试：`tests/test_agent.py` 用假 `orca` 脚本覆盖状态、`pair`、`setup`、`start`，并保留数据集桥接测试；全量 37 个 pytest 通过。
- 前端 `npm run build` 通过。
- 真实 Orca 验证：平台 iframe 成功加载 Orca Web，能看到 `HISplatform` 工作区和 `feat/platform-core`，Orca 的 Claude/Codex/OpenCode agent 列表正常显示。
- 已知 Orca Web 自身的控制台错误：WSL capability 读取失败、`linear.onLinkedIssueUpdated` 未知方法；属于 Orca Web 客户端内部问题，不影响主界面。

## 为什么这么干

- 用户明确要求使用成熟模块，不重复造 agent 轮子。Orca 已经把 agent 会话、路由、终端、工具、权限、插件和 Web UI 做完整，平台嵌入即可获得完整功能。
- 平台真正独特的部分是 HSI 业务：数据集、分裂、训练、模型适配、论文库、知识图谱和自动适配。这些保留为受控 API，供 Orca 内的 agent 调用。
- 删除自建引擎后，代码量和维护面显著下降，也不会与 Orca 后续功能重复或冲突。

## 效果怎么样

- 侧栏「智能体」打开即可使用完整 Orca：新建 bot、选择项目/worktree、启动 Claude/Codex/OpenCode、终端、任务、自动化、移动端配对。
- 平台仍能通过适配 API 让 Orca agent 完成文献补全、数据集桥接、模型诊断。
- 37 个 pytest、前端构建、真实 Orca iframe 加载均通过。

## 下一步

1. 如需在远程浏览器访问，需要把 Orca 运行时和平台一起做反向代理/端口映射（当前验证是本机 127.0.0.1）。
2. 可考虑在平台里增加“Orca 未安装/未启动”的一键安装脚本入口，但不要把 268 MB AppImage 提交到仓库。
3. 继续验证外部模型在桥接数据上的真实 smoke run。
4. 为 viewer 之外的细粒度权限（例如 researcher 是否允许 Orca 终端）补配置项。

## 补充 · 文献元数据改为上传时自动补全（2026-12-04）

用户指出详情页的「AI 补全」按钮不应是手动操作，要求上传时自动完成。已调整：

- 单篇 PDF 上传：`POST /api/papers/upload` 在保存后立即调用 `enrich_paper(online=None)`，从 PDF、文件名、Crossref/arXiv 补全空白字段；上传响应直接返回补全后的论文和 `adaptation` 变更。
- 压缩包上传：解压导入并提交后，后台线程对本次导入的论文批量补全（最多 100 篇），不阻塞上传响应。
- 本地批量导入：同样在提交后后台补全。
- 历史数据：应用启动时后台扫描缺作者/期刊/年份/DOI/摘要的论文，最多 20 篇自动补齐；现有论文在服务重启后会被回填。
- 详情页移除了「AI 补全」按钮；`POST /api/papers/{id}/enrich` 保留为内部/Orca agent 可调用的接口。
- 只填空字段，不覆盖用户已填写内容；标题仍是文件名时才替换。
- 新增测试 `test_upload_auto_enriches_metadata`，验证上传过程确实调用补全；全量 38 个 pytest 通过。

## 补充 · 全库文献补全与知识库重建（2026-12-04）

用户要求把当前论文库全部补全，并让知识库同步更新。

执行结果：

- 全库 214 篇，首次联网补全（6 线程）处理 212 篇（另 2 篇无需处理），159 篇有字段变更：
  - 作者 133 篇、摘要 17 篇、DOI/URL 各 34 篇、期刊 24 篇、年份 21 篇、分区 19 篇、标题 8 篇。
- 追加离线本地补全：
  - 从已保存的 PDF 正文补摘要 143 篇；
  - 从首页作者行补作者 7 篇；
  - 用 Crossref 回填/纠正标题 104 篇。
- 发现并修复了一个错误：离线标题启发式误把 111 篇标题改成 PDF 首行/期刊抬头。已用 Crossref/arXiv 原始标题回填 104 篇，其余 7 篇用文件名/PDF 标题人工规则修复；现在仅剩 3 个 `._` macOS 资源文件条目仍是文件名式标题（无效 PDF，未删除）。
- 最终剩余缺口（214 篇中）：
  - 作者 7 篇（主要是 `._` 伪 PDF、无正文内容、或 Crossref 无记录）；
  - 期刊 8、年份 7、DOI 8；
  - 摘要 52（Elsevier 双栏 PDF 摘要与关键词交错，未强行写入；其余多为出版商未提供摘要）；
  - 至少缺一个字段 54 篇。
- 知识库：`get_knowledge_graph()` 首次调用 `cached=false` 重建，第二次 `cached=true`；重建后 214 篇论文、768 位作者、49 个期刊/会议、110 个关键词、1161 个节点、1928 条边。新补的作者（如 Qi Wang、Qiang Li、Xuelong Li）已出现在图谱中。
- 新增维护脚本 `scripts/enrich_papers.py`，支持 `--workers`、`--limit`、`--offline`，可重复执行；知识图谱依靠论文 `updated_at` 指纹自动失效。

### 最终结果（二次修正后）

- 使用 `pdftotext` 的默认阅读顺序（不用 `-layout`）重新提取摘要，修复了双栏 PDF 摘要交错的问题；143 篇本地摘要全部替换为可读版本。
- 补齐后剩余缺口：作者 7 篇、期刊 8 篇、年份 7 篇、DOI 8 篇、摘要 11 篇；至少缺一个字段仅 13 篇（主要是 `._` macOS 伪 PDF、无正文或无 Crossref 记录的条目）。
- 207/214 篇已有作者，203/214 篇已有摘要。
- 知识图谱再次重建：214 篇论文、768 位作者、49 个期刊/会议、114 个关键词、1165 个节点、1927 条边。

### 最终最终（Nature 版式补充）

- 增加 Nature/Scientific Reports 版式的摘要提取（作者行之后、Introduction 之前），并清理 "Check for updates" 等版面噪声。
- 最终缺口：作者 7、期刊 8、年份 7、DOI 8、摘要 8；至少缺一个字段 **10 篇**。
- 剩余 10 篇：3 个 `._` macOS 伪 PDF（103/114/169）、无正文/无 DOI/无 Crossref 记录的条目（128/164/172/193/205）、仅缺 DOI 的 46、仅缺 venue/year 的 arXiv 条目 67。
- 知识图谱重建：214 篇论文、768 位作者、49 个期刊/会议、115 个关键词、1166 个节点、1928 条边。

## 补充 · Orca 页面“已重置连接”修复

- 现象：智能体页 iframe 显示灰色空白和“已重置连接。”。
- 诊断：Orca 运行时本身 ready，但 `orca repo list` 为空、`worktree current` 报 `selector_not_found`；此前注册的仓库/工作区不在了，导致 WebSocket 会话被断开。重新 `orca repo add --path .` 后恢复正常。
- 修复：`GET /api/agent/orca/web` 在配对失败时自动尝试重新注册当前仓库并重试一次；配对缓存改为按 `worktree_id` 区分，避免切换分支后复用旧 workspace 的链接。
- 前端 iframe 的配对 URL 改为 10 分钟稳定缓存 + 关闭窗口聚焦自动重取，避免页面聚焦时重建 iframe 导致连接重置。
- 真实浏览器验证：iframe 持续 43 秒、执行 Orca CLI 状态查询和 `orca pair` 后仍保持连接；Orca Web 自身仍有 WSL capability 控制台错误，不影响使用。

### 再次修复：不再缓存 pairing URL

- 复现：同一后端进程连续重新加载 `/agent` 时，第二次/第三次可能显示“已重置连接”或 “No workspaces found”。
- 原因：后端 `_PAIR_CACHE` 缓存 pairing URL 60 秒；iframe 重新挂载时复用已消费的 token，Orca 会重置连接。
- 修复：`orca_web_client()` 不再缓存，每次页面加载/刷新都调用 `orca pair` 生成新 token；前端 iframe 仍保持稳定，不因状态轮询重建。
- 验证：同一持久化浏览器 profile 连续加载 3 次，Orca Web 均正常显示工作区；Orca CLI 状态查询和 `orca pair` 不再影响已连接 iframe。

### 同源代理：只转发平台端口

- 用户通过 IDE 端口转发访问 `127.0.0.1:8010`，浏览器里的 `127.0.0.1:6768` 指向用户电脑，导致 iframe `ERR_CONNECTION_RESET`。
- 新增 `backend/hsi_platform/api/orca_proxy.py`：
  - `GET/HEAD /orca/*` → `http://127.0.0.1:6768/*`，代理 Orca Web 的 HTML/JS/CSS/字体；
  - `WS /orca/ws` → `ws://127.0.0.1:6768/?orca-client=web`；
  - 把 `orca pair` 配对码里的 `endpoint` 改写为 `ws://<平台 Host>/orca/ws`；
  - 代理请求不转发平台的 Cookie/Authorization；只读用户无法访问。
- `/api/agent/orca/web` 现在返回同源相对地址 `/orca/web-index.html#pairing=...`；前端 iframe 不再直接访问 6768。
- 浏览器实测：iframe 内 Orca 完整加载，所有请求都走 8011，无任何 6768 请求；点「刷新」会整页重载并生成新 pairing，刷新后仍正常；WebSocket 通过 `/orca/ws` 建立。
- 前端「刷新」改为整页 reload：只重挂 iframe 会复用 Orca 客户端的旧设备状态并触发 unauthorized。

### 去掉自动刷新

- 智能体页的 `orca-status` 查询原本每 30 秒 `refetchInterval`，在部分环境下会造成页面/iframe 抖动，看起来像自动刷新。
- 已移除 30 秒轮询和窗口聚焦自动重取；状态只在进入页面、手动接入/启动时查询。
- 80 秒浏览器监测：只有初始页面加载和 Orca iframe 首次规范化 URL 两次导航，没有周期性 reload。
- 「刷新」仍是用户主动点击后才整页重载（用于重新建立 Orca 配对）。
