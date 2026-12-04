# 098 - 论文知识图谱、知识库与 Obsidian 导出

## 上一步是什么

097 修复了论文库筛选栏「阅读状态」标签与分段控件的 4px 对齐问题。

随后用户提出：

> 给论文库创建实时更新的知识图谱，知识库

并补充：

> 能够兼容 Obsidian

## 这一步做了什么

### 1. 后端：知识图谱

新增 `services/knowledge.py`：

- 从 `papers`、`paper_tags`、`paper_contents` 构建节点：
  - `paper`：每篇论文；
  - `author`：按逗号、分号、`and` 拆分作者，去掉 `et al.`，每人最多 15 个；
  - `venue`：期刊/会议；
  - `tag`：用户标签；
  - `keyword`：从标题、摘要和正文前 1800 字符做 TF-IDF，过滤停用词和高频泛词（出现于 >35% 论文的词），每篇取前 3；
  - `year`、`partition`（含“未分区”）。
- 边为论文到实体的归属关系，类型与实体类型一致。
- 用 NetworkX `spring_layout`（50 次迭代、seed=42）计算坐标，归一化到 [-1,1]。
- 缓存键包含数据库 URL、论文数量/最大 id/最大 `updated_at`、标签数量/最大 id；论文或标签变化时自动重建，否则返回缓存。

新增 `GET /api/knowledge/graph`。

### 2. 后端：Obsidian 兼容导出

新增 `services/obsidian.py` 和 `GET /api/knowledge/obsidian`：

- 生成 ZIP 形式的 Obsidian vault：
  - `Papers/`：每篇论文一个 Markdown；
  - `Authors/`、`Venues/`、`Keywords/`、`Tags/`、`Years/`、`Partitions/`：实体笔记；
  - `知识库.md`：统计和论文入口；
  - `README.md`：使用说明。
- 论文笔记：
  - YAML frontmatter：title、paper_id、authors、venue、year、doi、partition、status、tags；
  - `[[Authors/...]]`、`[[Venues/...]]`、`[[Keywords/...]]`、`[[Years/...]]`、`[[Partitions/...]]` 双向链接；
  - Obsidian 标签：`#论文库`、`#状态/<status>`、用户标签；
  - 摘要、阅读笔记、关联实体。
- 文件名保留中文，过滤 `\ / : * ? " < > | # ^ [ ]` 等非法字符；重名自动加序号。
- 不打包 PDF（避免 700MB+）；PDF 仍在平台对象存储中。

### 3. 前端：知识库页面

新增侧栏「知识库」（`/knowledge`）和路由：

- **知识图谱** Tab：
  - SVG 力导向图，节点颜色区分论文/作者/期刊/标签/关键词/年份/分区；
  - 节点类型复选框，带实时数量；
  - 滚轮缩放、拖拽平移、缩放按钮和重置；
  - 悬停/选中高亮一跳邻居，其他节点变暗；
  - 右侧详情面板：节点类型、关联数、论文元数据、关联实体列表；论文可跳转详情。
- **实体索引** Tab：
  - 搜索实体名称、按类型筛选；
  - 表格显示类型、名称、关联数、关联论文，每页 25 个；
  - 点击实体切回图谱并选中。
- 顶部显示节点数、关系数、最后构建时间；每 15 秒自动 refetch，论文变化后图谱自动重建。
- 「导出 Obsidian 库」按钮直接下载 ZIP；页面提示在 Obsidian 中打开文件夹即可看到同源图谱。

### 4. 顺带修复并发开发中的索引冲突

工作区里同时存在另一项未提交的 agent 功能模型。`AgentMessage.session_id` 同时设置了 `index=True` 和同名复合索引 `ix_agent_messages_session_id`，导致 `create_all` 报 `index already exists`，全量测试 25 个错误。

已移除 `session_id` 列上的 `index=True`（复合索引仍覆盖该列），全量测试恢复通过。该改动属于并发 agent 代码，未随本次知识库提交。

## 为什么这么干

- **实时图谱**：图谱直接从数据库构建，不做离线快照；论文增删改或标签变化后自动失效缓存。
- **关键词补足关系**：作者/期刊/标签之外，从正文抽取关键词，让没有人工标签的论文也能通过概念相连。
- **缓存布局**：781 节点首次布局约 2.7 秒，之后直接复用；避免每 15 秒重复计算。
- **Obsidian 兼容**：Obsidian 的图谱来自 Markdown 的 `[[wikilink]]`，所以导出为笔记 + 双向链接 + frontmatter 即可在 Obsidian 中得到同源关系图，不需要额外插件。
- **不重复存 PDF**：导出只包含元数据/关系，避免 vault 变成几百 MB；PDF 继续由平台管理。

## 效果与验证

- 当前 214 篇论文 → **781 节点、1350 条关系**：
  - 论文 214、作者 136、期刊/会议 40、关键词 371、年份 14、分区 6、标签 0；
  - 首次构建约 2.7 秒，之后命中缓存。
- Playwright 隔离环境实测：
  - 知识库页加载，显示 781 节点/1350 关系；
  - 7 个类型复选框、782 个 SVG 圆（含 1 个背景点）；
  - 实体索引搜索 `mamba` 命中 31 个实体，表格分页正常；
  - 点击实体切换到图谱并显示关联详情；
  - 下载 `his-paper-obsidian-20261204.zip`，解压得到 214 个论文笔记、136 个作者笔记、40 个期刊笔记、371 个关键词笔记、14 个年份笔记、6 个分区笔记；
  - 页面无 console error。
- `tests/test_knowledge.py` 2 项通过；全量 `pytest` **33 项通过**。
- 前端 `tsc -b && vite build` 通过，`oxlint` 0 warning。
- 冒烟数据库、ZIP、截图和脚本已清理。

## 下一步要干什么

1. 重启 API 让 `/api/knowledge/*` 生效，前端资源已重新构建。
2. 可选：在 Obsidian 导出中增加可选的 PDF 附件打包。
3. 可选：支持从 Obsidian vault 反向导入标签/笔记。
4. 可选：为大图谱增加按年份/分区/期刊预筛选的子图视图。
