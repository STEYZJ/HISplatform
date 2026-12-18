# 更新日志

本项目的所有重要变更都记录在此文件中，格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循语义化版本。

## [Unreleased]

### 新增

- 个人模型 API 配置与独立走账：每个用户可配置自己的模型服务商（deepseek/openai/anthropic/google/moonshot/qwen/zhipu/custom）、Base URL、模型与 API Key（Fernet 加密保存，仅返回 `****abcd` 掩码），按个人参考单价估算费用并记录独立用量账本与月度预算（超预算返回 402）；管理员可查看全平台走账总览。新增 `GET/PUT/DELETE /api/agent/llm/config`、`POST /api/agent/llm/config/test`、`GET /api/agent/llm/usage`、`GET /api/agent/llm/billing`。
- 流程智能体：论文详情支持 AI 校对/补全（只填空字段与建议标签，不覆盖已有内容、不改 status/title/notes），数据集、模型、实验详情支持 AI 诊断/分析；每次调用以个人 API 执行、写入 `AgentTask` 与 `agent_usage_events` 个人账本；新增 `POST /api/agent/workflows/{paper,dataset,model,run}/{id}`。
- 服务器部署模板与文档：`deploy/`（systemd 服务、每日备份 timer、nginx/TLS 示例、logrotate、安装脚本）与 `docs/deployment.md`；`scripts/start.sh` 日志改为追加。
- 安全与可观测性：安全响应头（CSP/HSTS/X-Frame-Options 等，`/orca*` 跳过 CSP）、可信代理、请求 ID、结构化日志、Prometheus `/metrics`、`/api/health/detailed`、告警 Webhook、客户端错误上报（`POST /api/client-errors` 与前端 ErrorBoundary）、`/api/system` 安全状态与 warnings。
- 通用 API 限流（general/heavy/upload 桶）、用户存储配额（`HISPLATFORM_USER_STORAGE_QUOTA_GB`，超限 413）与每用户活动实验并发配额（`HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER`，超限 429）；新增 `GET /api/auth/quota`。
- CI/CD 与质量：后端覆盖率门槛（`--cov-fail-under=55`）、Playwright 冒烟测试 job、CodeQL + Dependency Review、Dependabot、tag 发布工作流；新增 `cryptography>=42` 与 `pytest-cov>=5.0` 依赖。

### 变更

- 备份脚本支持 `HISPLATFORM_BACKUP_BASE` 与 `--keep N` 保留轮转；`scripts/start.sh` 日志改为追加并配套 logrotate。
- 目录整理：`docker/model-runner` 移至 `deploy/docker/model-runner`，新增 `deploy/` 与 `scripts/README.md`。
- 前端页面按路由懒加载并拆分共享依赖 chunk（react-vendor/react-aria/recharts 等，入口约 128.6KB，无 >500KB 警告）；新增 ErrorBoundary 与全局 `error`/`unhandledrejection` 上报（10 秒去重、每页上限 20）。
- 测试数量更新为后端 158 个用例（新增 43：agent_llm 15、observability 8、rate_limit 8、quotas 11、备份脚本 1）/ 前端 8 个文件 73 个用例；OpenAPI 快照 93 paths。

### 安全

- 登录限流改为 `(IP, 用户名)` / 全局用户名 / 全局 IP 三桶，修复内存淘汰绕过；限制登录输入长度。
- 备份/恢复脚本防止危险目标覆盖、恢复前校验与回滚、权限收紧（700/600）。
- 外部推理标签严格校验、拒绝陈旧输出、隔离敏感环境变量与相对路径脱敏。
- 依赖与迁移：Alembic 基线 0001 及 0002 迁移（业务表 42 → 44：新增 `user_llm_configs`、`agent_usage_events`）；API Key 使用 Fernet 加密保存（密钥来自 `HISPLATFORM_AGENT_SECRET_KEY` 或 `var/agent-llm.key`），日志与接口不回传明文。

### 修复

- 可信代理按 `X-Forwarded-For` 从右向左跳过可信代理解析真实客户端 IP，修复客户端伪造最左侧条目绕过限流/审计 IP 的问题；`X-Forwarded-Proto` 仅在可信 peer 下采信。
- 个人 API：切换服务商或 Base URL 必须重新填写 API Key（避免旧 Key 发送到新地址）；Base URL 拒绝 loopback/私网/链路本地/保留地址（SSRF 防护，可用 `HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS` 显式放行本地网关）及 query/fragment；预算检查加入保守预估与并发预留；模型包解压增加总量与解压过程上限；配额检查前移并校验数据集版本归属。
- `/metrics` 仅接受 `Authorization: Bearer`（移除 `?token=` 避免令牌进入日志），路径指标限制基数；`/api/health/detailed` 脱敏错误详情并纳入通用限流；客户端错误上报增加每 IP 限额；CSP 跳过 `/api/docs` 兼容 Swagger UI。
- 前端 Agent 分段切换保持 Orca iframe 挂载避免复用已消耗的配对 token；结果弹窗补充 `succeeded` 状态；错误上报移除 URL query/hash 并对对象字段脱敏。
- `scripts/start.sh` 日志追加并关闭 uvicorn 自带访问日志（避免重复与 query 泄露）；端口默认统一为 8010；备份 `--keep` 仅清理基准目录内时间戳目录。
- 修复 `cleanup_orphan_files([])` 可能触发全库清理的隐患。
- 修复测试隔离环境变量，测试不再写入真实 `data/tmp`。
- 修复中文/残留英文 UI 文案与过期文档描述。

## [0.1.0] - 2026-12-16

### 新增

- 高光谱图像分类实验平台初版：数据集入库与版本、多种 split 协议、原生模型训练与外部模型适配器、实验调度与对比中心、论文库与知识图谱、Orca 智能体内嵌、多用户权限与审计、对象存储、Alembic 迁移、备份/巡检/保留策略、CI 与前端单测。
