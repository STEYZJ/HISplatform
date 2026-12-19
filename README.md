# HISplatform · Hyperspectral Image Classification Experiment Platform

English | [中文](README.zh-CN.md) | [Architecture (Chinese)](docs/architecture.md)

HISplatform is a local-first experiment platform for hyperspectral image (HSI) classification. It connects dataset ingestion, train/validation/test splitting, model training, metric/artifact tracking, and experiment comparison in one workspace. The backend is FastAPI + SQLite + MinIO; the frontend is React 19 + Vite 8 + Tailwind CSS 4, built with BoardUI free components (React Aria Components).

Version `0.1.0` (development branch `feat/server-production`) targets single-machine experiments by default. The API binds to localhost by default, and the scheduler runs each training job in a dedicated tmux session, so browser/SSH disconnects or API restarts do not interrupt training. It includes local multi-user accounts, role-based permissions and user management, evaluation-correctness safeguards (train-only preprocessing, final-only test evaluation, AA ignoring zero-support classes, non-contiguous GT class mapping, benchmark grouping by version/split/protocol, explicit inference `split_id` evaluation scope and safe checkpoint loading), security headers, request IDs/structured logs, Prometheus metrics with liveness/readiness probes, alert webhook, general API rate limiting, per-user storage and active-run quotas, personal API configuration with isolated billing, external agent access (user-installed agents + personal API token scopes + platform MCP tools + personal OpenAI-compatible model gateway), platform-native agent chat (shared Orca is admin-only), MFA and OIDC SSO, personal API tokens, AI workflow actions, benchmark matrix/parameter sweeps/experiment bundles, visualization views and exports, run completion notifications (SSRF-hardened), disk watermark alerts, object-storage encryption at rest, SQLite/object-storage backup and restore, consistency inspection, retention cleanup, and single-server systemd/nginx/logrotate templates under `deploy/` plus optional independent Worker/load-balancer/PostgreSQL templates (still single-machine/single-worker by default; see [docs/scaling.md](docs/scaling.md)).

## Contents

- [Features](#features)
- [Current status](#current-status)
- [Architecture](#architecture)
- [Directory layout](#directory-layout)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [UI pages](#ui-pages)
- [Workflow](#workflow-dataset--split--run--compare)
- [Model integration status](#model-integration-status)
- [Model assets and container runtime](#model-assets-and-container-runtime)
- [Users and permissions](#users-and-permissions)
- [Project boundaries and read-only sources](#project-boundaries-and-read-only-sources)
- [Database and object storage](#database-and-object-storage)
- [Adding an external adapter](#adding-an-external-adapter)
- [Testing and verification](#testing-and-verification)
- [Troubleshooting](#troubleshooting)
- [Privacy, licensing, and data compliance](#privacy-licensing-and-data-compliance)
- [Related documents](#related-documents)

## Features

- **Dataset ingestion**: scan a local directory or upload `.mat`, `.npy`, `.npz`, `.tif/.tiff`, and official split masks; ZIP/TAR archives (`.zip`, `.tar`, `.tar.gz`, ...) are also accepted up to 5 GB each, safely extracted, and unwrapped from a single top-level folder. Auto-detect the 3-D cube and 2-D ground truth; compute class counts and labeled pixels; generate RGB/GT previews; GT/cube spatial-size mismatches are rejected at ingest/load instead of marking the dataset ready.
- **Versioned datasets**: each dataset can have multiple versions with shape, bands, dtype, class table, file list, and warnings; non-contiguous/non-1-based GT class IDs are supported by mapping sorted original IDs to contiguous internal labels (class names/confusion matrices/inference stay aligned, no migration needed); soft-deleted datasets/versions return 404.
- **Multi-dataset runs**: choose a model first, then select one or more compatible datasets; the same parameters and split policy are applied to each dataset as separate runs.
- **Splits**: automatic defaults, per-class ratios, per-class fixed counts, manual per-class train/val/test counts, existing splits, reference protocols, and predefined masks; split labels map sorted class IDs to contiguous internal labels; dataset detail supports version switching, dataset editing, and split preset selection/save/delete with form validation.
- **Split fingerprints**: splits are stored as `.npz` and hashed by content; identical splits are reused for reproducibility.
- **Native training**: SVM, MLP, 1D-CNN, 2D-CNN, 3D-CNN, HybridSN; PCA, patches, dihedral augmentation, AMP, cosine/step schedulers, and early stopping; min-max/PCA fit only on train-split labeled pixels and are persisted in checkpoint/config/summary/environment to avoid test leakage; native training params are validated server-side against the schema.
- **Per-epoch metrics**: OA, AA (averaged only over classes with support > 0), Kappa, per-class accuracy/F1/support, and confusion matrices; validation metrics are committed every epoch while the test split is evaluated once on the final model (`final_test` point appended to `history.jsonl`), streamed to the UI.
- **Checkpoints and maps**: best/last checkpoints (with fitted preprocessing transform and class IDs), full-scene classification maps, and native PyTorch/SVM checkpoint inference (PyTorch loads with `weights_only=True`; SVM rejects imported/untrusted checkpoints, remains compatible with legacy bare SVC checkpoints but marks `legacy_refit`/`legacy_warning` when no transform exists); inference requests accept an optional `split_id`—with it standard metrics are computed on that split's test pixels, without it only `full_scene_metrics` reference metrics are stored.
- **Run management**: single runs or multi-seed groups; notes; queueing, GPU selection, cancellation, retry, deletion.
- **Comparison**: supports `runs` and `groups` URL params, group selection/preview, a saved-comparison panel (list/view/delete, JSON/CSV/Markdown export, save current comparison with name/notes), and comparison selection validation/deduplication; compare final metrics, curves, per-class accuracy, confusion matrices, maps and configuration differences with split/dataset warnings and loading/error states; comparison requests validate and deduplicate run/group IDs.
- **Resource cost**: runs sample GPU memory/utilization, CPU and RAM peaks every 3 seconds; run detail shows the cost, and the scheduler uses the same model's historical GPU peak to avoid starting on a GPU without enough free memory.
- **Disk watermark monitoring**: `/api/system`, `/api/dashboard`, and `/api/storage` return disk usage, `level` (`ok`/`warning`/`critical`), and thresholds; `storage.warnings` carries Chinese alert text. Dashboard and Settings show disk status and a warning bar (default 85% warning, 95% critical).
- **Backup and restore**: `scripts/backup.sh` hot-backs-up SQLite (`.backup`, falling back to the Python backup API, plus `PRAGMA integrity_check`) and incrementally backs up local/MinIO objects, cross-checking database `files.object_key` references against the object index before writing `manifest.json` (missing referenced objects fail the backup with no manifest); supports `HISPLATFORM_BACKUP_BASE`, `HISPLATFORM_BACKUP_KEEP` and `--keep N` to remove only strict timestamp directories (skipping `pre-restore-*` etc.); `scripts/restore.sh` refuses to restore while the API process, Worker process/file lock/PID, `queued/starting/running/cancelling` runs or tmux sessions exist, validates manifest/integrity/SHA-256 and object counts, snapshots current objects before touching the database (snapshot failure aborts without DB changes), stages/validates the DB temp file and atomically swaps it; local objects are restored into a sibling staging directory, verified, then atomically swapped (failures leave existing objects untouched); MinIO restore failures roll back objects best-effort from the snapshot and roll back the DB (newly written orphan objects may remain). Personal API encryption keys (`HISPLATFORM_AGENT_SECRET_KEY` or `var/agent-llm.key`) and the object-storage encryption key (`HISPLATFORM_STORAGE_ENCRYPTION_KEY` or `var/storage-encryption.key`) are not included in backups and must be backed up separately; with object-storage encryption enabled, backup output is decrypted plaintext unless the backup volume/disk is encrypted. See [docs/backup-restore.md](docs/backup-restore.md).
- **Server deployment**: `deploy/` provides systemd units (non-root, auto-restart, append logs, basic hardening, `UMask=0077`), daily backup service/timer (03:30, `UMask=0077`), nginx TLS reverse-proxy template (80→443, large uploads, SSE/WebSocket, `/metrics` local-only), logrotate template and `install-systemd.sh` (`--dry-run`, `--with-nginx`, `--with-worker`, `--server-name`, `--ssl-cert/--ssl-key`, `--python`, `--backup-base/--backup-keep`, `--user/--group`, `--no-start`, `--root`; restores the previous nginx config when `nginx -t` fails; tightens `.env`, `var` state dirs, logs, backups, DB and key permissions). `--with-worker` installs a separate worker unit and an API drop-in setting `HISPLATFORM_EMBEDDED_SCHEDULER=false`; worker unit and load-balancer nginx templates are also provided, with multi-node/scaling guidance in [docs/scaling.md](docs/scaling.md). See [docs/deployment.md](docs/deployment.md).
- **Consistency inspection**: `scripts/check_consistency.py` detects missing objects, orphan objects, unreferenced FileRecords, and unmanaged SQLite tables; it supports `--json` and `--fix`. `--fix` only deletes unreferenced FileRecords whose objects are missing and never deletes objects or extra tables.
- **Retention policy**: a background worker runs once at startup and every 6 hours to prune expired audit events (90 days), old `data/tmp` files (24 hours), old `var/logs` files (14 days, skipping `api.log`/`minio.log`), and stale `var/work/run_*` directories of terminal runs; preview with `python -m hsi_platform.cli prune --dry-run`.
- **Storage split**: SQLite stores metadata, indexes, parameters, and metrics; MinIO stores datasets, splits, checkpoints, maps, and logs. A local object-store fallback is available.
- **Model registry**: native and external models share one registry; external models are described by YAML adapters. Each model detail lists its paper (title, authors, venue, DOI) and a local PDF when available; model lists/details provide a doctor result dialog (doctor is admin-only), model-package import is admin-only with 409 no-overwrite on existing slug/package adapters, and soft-deleted models return 404.
- **External model inference extension point**: adapter YAML supports an optional top-level `inference:` block (entry, checkpoint flag, overridable CLI flags, label-map/classification-map globs). A model's `capabilities.inference` is true only when `inference.entry` is configured, which is required to create an inference run. All 19 existing adapters currently leave `inference` unconfigured, so external inference remains an extension point that needs per-model configuration and real verification.
- **Paper library**: a sidebar library for the literature you read. Upload a single PDF or a ZIP/TAR archive containing several PDFs (up to 5 GB per file or archive, 10,000 PDFs per archive); during upload the platform fills title, authors, venue, year, DOI, abstract and a coarse CAS partition from the PDF, filename and Crossref/arXiv (blank fields only). The platform verifies PDF file SHA-256, text fingerprints, DOI, normalized titles and near-identical titles, so identical files or identical document text are never stored twice; a "check duplicates" report lists any matches. Filter by journal, year, partition, tags, reading status and favorites. Keywords are extracted from titles, abstracts and PDF text, shown on cards and details; clicking a keyword on a card fills the search box. Search covers title, authors, venue, keywords, abstract, notes and the PDF full text, with fuzzy matching for title/author/venue typos, and the PDF can be read on its detail page.
- **Paper knowledge graph and knowledge base**: the sidebar "Knowledge" page builds a live graph of papers, authors, venues, tags, keywords, years and CAS partitions. An Obsidian-style force layout renders on canvas: drag any node and its neighbours follow in real time, pan the canvas, zoom with the wheel, auto-avoid label overlaps, and fit the view. Filter node types, click a node for connected papers, search and page through the entity index; the graph is re-checked every 15 seconds. Export an Obsidian-compatible Markdown vault (YAML frontmatter, `[[wikilinks]]`, Obsidian tags) and open the folder in Obsidian to get the same relationship graph.
- **AI agents (Platform agent, External agent, and Orca)**: the sidebar "Agent" page has four segments: "Platform agent" (default; per-user sessions/messages, personal API billing and a controlled tool loop), "External agent" (user-installed agent access, token scopes, MCP HTTP/stdio bridge and personal OpenAI-compatible model gateway; see [docs/external-agent.md](docs/external-agent.md)), "Orca agent", and "Personal API & billing". "Orca agent" embeds Orca's own complete web client (install and run [Orca](https://orca.dev/download) locally): the platform detects the runtime, registers the repository, issues the pairing link, hosts the iframe, and proxies Orca HTTP/WebSocket under `/orca/`, so the browser only needs the platform port; sessions, model/CLI routing, tool calls, terminals, workspaces, permissions, plugins and automation all come from Orca. The available agents are whatever `orca agent installed` reports (Claude, Codex, OpenCode, ...). The platform also provides controlled adaptation APIs (paper enrichment, dataset bridge, model diagnosis), the "Personal API & billing" segment (personal model API config, connection test, monthly cost/budget/usage details, admin all-user billing overview) and detail-page AI workflow buttons. **The platform agent, platform workflows and external-agent model gateway use the personal API and bill the personal ledger; the embedded Orca tab is an admin-only shared runtime on the server whose chats/accounts/billing are independent of the platform and not charged to the personal ledger.** The four automatic flows (upload-time paper enrichment, model-package adaptation, dataset bridges, unsupported-dataset loader changes) run on **ZCode + DeepSeek** background tasks by default; the Settings page can switch each one to the legacy backend implementation or turn it off. Orca starts/stops with the platform, while an already-running instance is only attached and never stopped. ZCode is used only by the background task worker; this ZCode build's interactive TUI fails on a `.ts` source, so use Claude/Codex/OpenCode for manual Orca chats.
- **Personal API and isolated billing**: each editor (admin/researcher) configures their own provider (deepseek/openai/anthropic/google/moonshot/qwen/zhipu/custom), base URL, model and API key in Agent → Personal API & billing; the API key is Fernet-encrypted (key from `HISPLATFORM_AGENT_SECRET_KEY` read via Settings from process env/`.env` with env precedence, or `var/agent-llm.key`, API only returns a `****abcd` mask, logs/errors are redacted); changing provider or base URL requires re-entering the API key, and base URLs reject loopback/private/link-local/reserved targets by default (SSRF guard; use `HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS` allowlist for local gateways) and reject query/fragment components. Supports input/output reference prices per million tokens, currency and monthly budget (402 when exceeded); budget check+reservation is atomic under one in-process lock shared by chat and the gateway, and reservations are always released in `finally` even if ledger recording fails; every call (success or failure) writes an independent `agent_usage_events` ledger row, `GET /api/agent/llm/usage` shows personal details, and admins use `GET /api/agent/llm/billing` for the all-user overview. Platform-native agent chat, background automatic tasks (when the user configured a personal API), and the external-agent personal model gateway also use this configuration and bill the personal ledger; the external-agent model gateway supports OpenAI-compatible providers only (Anthropic/Google protocols are not translated), and when an agent talks directly to its own provider account the cost stays at the provider and is not written to the platform ledger.
- **AI workflow actions**: paper detail "AI proofread/complete", dataset detail "AI diagnose", model detail "AI diagnose", run detail "AI analyze" execute through the user's personal API and create an `AgentTask` (`llm_paper`/`llm_dataset`/`llm_model`/`llm_run`). The paper workflow only fills blank authors/venue/year/doi/abstract and up to 5 suggested tags without overwriting existing fields or changing status/title/notes; `apply=false` previews suggestions only. Results open in a dialog with summary, suggestions and token/cost; 400/402/404/502 errors guide users to configure the API or adjust the budget. **Note: the embedded Orca tab is an admin-only shared runtime on the server whose internal accounts, models and billing are separate from the platform and not charged to the personal ledger; use the "Platform agent" tab for personal-ledger billing, or install an agent on your own machine and connect it through "External agent".**
- **Platform-native agent chat**: `/agent` now has four segments: "Platform agent" (default), "External agent", "Orca agent", and "Personal API & billing", with `?tab=` deep links; Orca is admin-only. "Platform agent" saves per-user chat sessions and messages in the database; the backend runs a JSON-Action tool loop (list/read files, whitelisted writes to `adapters/`, `vendor/models/`, `var/model_packages/`, task directories, read-only CLI by default, `finish`) using the user's own configured model API and billing it to the personal ledger; `var/` is denied except `var/model_packages` and task work directories, and sensitive suffixes/names such as `.key/.pem/.p12/.pfx/.jks/.env/secret/credential/.ssh/.aws/.kube` are rejected. Background automatic tasks use the creator's personal API when configured, otherwise fall back to ZCode (sanitized subprocess env); task-kind-specific CLI mutations are limited to controlled whitelists (literature: papers enrich/apply, model_import/dataset_script: models doctor, dataset_bridge: datasets bridge), and the task queue atomically claims queued->running, requeues running tasks with attempts<2 after restart, and marks exhausted tasks failed.
- **External agent access (user-installed agents, MCP, and personal model gateway)**: users can install Orca, Claude Code, Codex, OpenCode, etc. on their own machines and connect to the platform with a personal API token (`read`/`write`/`agent` scopes; default remains `read,write`; token creation offers an "External agent access" preset), so the server no longer needs a per-user agent runtime. `POST /api/mcp` provides a Streamable HTTP JSON-RPC 2.0 MCP server (protocols `2024-11-05`/`2025-03-26`/`2025-06-18`, 121 schema-generated semantic tools (covering platform/system/settings/users/audit, datasets/splits/visualization, models/assets, runs/inference/bundles, benchmarks/comparisons/groups, papers/knowledge/files, personal API/agents/Orca) plus 3 universal tools (`list_platform_api_endpoints`, `describe_platform_api_operation`, `platform_api_request`) that discover and call any `/api/**` REST endpoint with JSON/query support and Base64 multipart uploads; SSE event streams, >8 MB `/api/files` downloads and full large bundles stay on the SDK/CLI/REST transport) that forwards in-process through ASGI to existing REST APIs, reusing user roles, quotas, rate limits and audit logging; `sdk/hsi_mcp.py` is a zero-third-party-dependency stdio bridge. The personal OpenAI-compatible gateway `GET /api/agent/gateway/v1/models` and `POST /api/agent/gateway/v1/chat/completions` uses the user's stored `UserLLMConfig` and records calls in the personal ledger under the monthly budget (402 when exceeded), supports `tools`/`tool_choice` and SSE streaming, and supports OpenAI-compatible providers only (Anthropic/Google are not translated; agents can use their own provider account and only connect MCP). `GET /api/agent/external/config` (editor only) returns connection details without secrets. The Agent page adds an "External agent" segment with token, MCP HTTP/stdio, gateway configuration and boundaries; see [docs/external-agent.md](docs/external-agent.md). Shared Orca APIs/proxy/WebSocket and MCP Orca tools are admin-only (researcher 403/WS 1008); model-package import/doctor are admin-only; `retry_agent_task` is creator-or-admin; file downloads in the shared workspace require login.
- **Authentication additions (MFA, OIDC SSO, API tokens)**: TOTP MFA with recovery codes, login MFA challenge and account-settings management; OIDC SSO (PKCE, JWT verification, optional automatic user creation, admin group mapping; binds existing accounts by email only when `email_verified=true`, never auto-binds by username, never stores unverified emails) with an SSO button on the login page; password changes, MFA enable/disable, and admin password resets revoke the user's other sessions while keeping the current one; personal API tokens (`hsi_pat_...`) managed in account settings. Token scopes are limited to `read`/`write`/`agent` and validated/canonicalized (default `read,write`); token creation offers "External agent access (read/write + gateway)" (`read,write,agent`) and "Read-only" (`read`) presets; tokens support expiry, revocation, and `Authorization: Bearer`. `require_user` enforces `read` for GET/HEAD/OPTIONS and `write` for other methods (except `/api/mcp`, which handles per-tool scope and requires `agent`); `require_agent_scope` requires a real user account ID and the `agent` scope, so MCP and the gateway need a new `agent` token (existing `read,write` tokens still work for normal API and SDK/CLI). `sdk/` provides the Python SDK, CLI, and stdio MCP bridge `hsi_mcp.py`.
- **Benchmark matrix and leaderboard**: `/benchmark` page (BoardUI DateRangePicker for dates) shows the benchmark matrix and leaderboard; cells are grouped by model + dataset version + split fingerprint + protocol (`split_method|val_is_train`), expose `dataset_version_id`, `dataset_version`, `split_fingerprint`, `split_method`, `val_is_train`, `protocol`, ranking rows expose `protocols`/`mixed_protocols`, imported-bundle/source_bundle/imported-metrics runs are excluded, and `/api/benchmarks`/`export`/`leaderboard` accept `dataset_version_id`, `split_fingerprint`, `split_method`, `protocol`, `val_is_train` filters with CSV/Markdown/LaTeX export.
- **Parameter sweeps and experiment bundles**: `POST /api/runs/sweep` submits a Cartesian product of parameters (optional `split_id`; auto default split when omitted; one RunGroup; native and external params validated server-side); experiment bundle zip export/import via `GET /api/runs/{id}/bundle` and `POST /api/runs/import-bundle`, including an environment snapshot (`environment.json` artifact) for reproducibility.
- **Visualization**: classification-map zoom/pan/overlay viewer and GeoTIFF labels export (`/api/runs/{id}/classification-map.tif`); dataset detail pixel spectral curve (`/api/dataset-versions/{id}/pixel-spectrum`) and split map PNG (`/api/dataset-versions/{id}/split-map.png`).
- **Run completion/failure notifications**: per-user webhook and SMTP email notifications when a run completes or fails; configured via `/api/auth/notifications`; webhook validation/delivery blocks credentials and hosts resolving to loopback/private/link-local/reserved/multicast/unspecified addresses after DNS (SSRF guard), disables redirects (`follow_redirects=False`), and supports explicit `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS` host/IP/CIDR allowlisting; notification settings validation reuses the same logic.
- **API v1 alias**: `/api/v1/...` is transparently rewritten to `/api/...` with an `X-API-Version: v1` response header.
- **Independent Worker and scaling deployment**: `python -m hsi_platform.worker` runs scheduler/agent tasks/retention/alerts; a `var/worker.lock` flock prevents duplicate schedulers; `HISPLATFORM_EMBEDDED_SCHEDULER=true|false`; `deploy/install-systemd.sh --with-worker` installs a worker unit and API drop-in; `deploy/systemd/hisplatform-worker.service.in` and `deploy/nginx/hisplatform-lb.conf.in` plus [docs/scaling.md](docs/scaling.md) (multi-node, load balancing, optional PostgreSQL extra `pip install -e ".[postgres]"`, staging verification required, SQLite single-writer, no RLS, one worker only, sticky sessions for Orca, in-memory rate limits per process).
- **Object-storage encryption at rest**: AES-256-GCM chunked streaming format `HISENC1`, transparent to the object store; `HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true` by default, key from `HISPLATFORM_STORAGE_ENCRYPTION_KEY` or auto-generated `var/storage-encryption.key` (mode 600); backward-compatible reads of plaintext objects; losing the key means losing encrypted objects, so back up the key separately; backup output is decrypted plaintext unless the backup volume/disk is encrypted (database file encryption remains the infrastructure's OS disk-encryption responsibility).
- **SDK and CLI**: `sdk/` provides `HSIClient`/`HSIClientError`, CLI commands (health, runs list/get/wait, datasets upload, benchmarks, bundle download/import), and the zero-third-party-dependency MCP stdio bridge `sdk/hsi_mcp.py`; token via env or argument; see [sdk/README.md](sdk/README.md).
- **Security headers and trusted proxies**: enabled by default (`X-Content-Type-Options`, `X-Frame-Options=SAMEORIGIN`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`, CSP skipped for `/orca*`, HSTS under HTTPS or `X-Forwarded-Proto: https`); `HISPLATFORM_TRUSTED_PROXIES` (comma-separated IP/CIDR) only trusts forwarded headers when the direct peer matches, walking `X-Forwarded-For` from right to left and skipping trusted proxies so forged leftmost entries are ignored (use `127.0.0.1` for same-host nginx). CSP is skipped for `/orca*` and `/api/docs` (Swagger UI uses CDN/inline scripts). CORS is disabled by default (`HISPLATFORM_CORS_ORIGINS` empty array); `/api/system` exposes a `security` section and configuration warnings. File responses render inline only for safe passive types (PNG/JPEG/GIF/WebP/PDF/plain text); HTML/SVG/JS/XML/unknown are forced to attachment + `application/octet-stream` + `X-Content-Type-Options: nosniff`, with sanitized filenames preventing header injection.
- **Observability and alerts**: middleware generates/passes through `X-Request-ID` and returns it in headers, with `request_id` in `/api/health`, `/api/health/live`, `/api/health/ready`, `/livez`, `/readyz`, `/api/health/detailed` (which also returns `status: ok|degraded`), `/api/client-errors`; liveness probes return 200 while readiness probes check a DB query and object-store `ready` and return 503 without leaking internals/secrets (both `include_in_schema=False` and rate-limit exempt); `/api/health` keeps its lightweight compatibility semantics. Optional single-line JSON logs (`HISPLATFORM_LOG_JSON`) and access-log toggle (query strings excluded); Prometheus `/metrics` exposes request count/duration, uptime/memory, DB/queue/storage/disk/object-store readiness (loopback-only by default, or `Authorization: Bearer` when a token is configured); `/api/health/detailed` checks DB/object store/scheduler/disk; background `AlertWorker` periodically checks disk/object store/DB and POSTs JSON alerts to `HISPLATFORM_ALERT_WEBHOOK_URL` (throttled by `type:level`); frontend `ErrorBoundary` and global `error`/`unhandledrejection` reports go to `POST /api/client-errors` (10-second dedupe, max 20 per page, written as `kind=client_error` audit events).
- **General API rate limiting and quotas**: `RateLimitMiddleware` keys by identity (token hash first, otherwise client IP) with `general` (600/min), write `heavy` (60/min) and upload/import `upload` (30/min) buckets, returning 429 + `Retry-After` + `X-RateLimit-*`; `/api/runs/import-bundle` uses the upload bucket; health/liveness/readiness probes (`/api/health`, `/api/health/live|ready`, `/livez`, `/readyz`), auth-status/login endpoints and non-`/api` paths consume no quota; `/api/health/detailed` remains in the general bucket, and SSE counts as one request. Per-user storage quota `HISPLATFORM_USER_STORAGE_QUOTA_GB` (owner-based deduplicated FileRecord accounting for dataset files/splits, run artifacts/checkpoints, paper PDFs; 413 when exceeded; model packages are checked at import but not counted in usage yet) and active-run concurrency `HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER` (counts queued/starting/running/cancelling; checked before batch create/retry/inference; 429 when exceeded); quota checks share an in-process lock to reduce TOCTOU races; `GET /api/auth/quota` returns personal usage/quota (admins may query another user).
- **Model assets**: every successful training run creates an immutable model asset bound to its best checkpoint. Model assets are the trained weight products; experiment records are the execution history (including failed and inference runs). Groups are keyed by base model; code variants are listed first, followed by assets grouped by dataset/seed/parameters. Renaming never overwrites older assets.
- **Container runtime**: external models default to the Docker runtime (`HISPLATFORM_MODEL_RUNTIME=docker` sandbox, host runtime still available as a trusted fallback), running in an image built from the working conda environment and isolating cross-repository Python/CUDA dependencies; containers mount only model source read-only, data read-only, sandbox links read-only and the run work directory read-write, with `--network=none`, `--ipc=private`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--read-only`, tmpfs `/tmp` and pids limits, and dangerous `docker_extra_args` overrides are filtered.
- **Database migrations**: Alembic (`alembic.ini` + `migrations/`, migrations `0001`–`0005`: `0001` baseline 42 ORM business tables, `0002` adds `user_llm_configs` and `agent_usage_events`, `0003` adds personal-agent chat sessions/messages, `0004` adds MFA/OIDC columns, `0005` adds `api_tokens` and notification fields, 47 ORM business tables total; 48 SQLite tables including `alembic_version`); fresh databases run `upgrade head`, legacy databases repair historical columns/indexes then `stamp 0001` and continue to head, and versioned databases upgrade to head.
- **Drag and drop**: drop dataset files anywhere on the Datasets page to ingest; drop a model `.zip` with `adapter.yaml` (up to 5 GB) to register an adapter (admin-only, 409 no-overwrite, doctor runs in an isolated subprocess).
- **BoardUI interface system**: BoardUI free components and design tokens (sidebar, stat cards, tables, forms, modals, toasts, charts, date range picker, auth card), with a fixed sidebar, centered content, clear hierarchy, right-aligned numbers, semantic colors, light/dark themes, and a mobile drawer; unified `ErrorState`, busy/error handling and permission guards across pages, numeric inputs keeping string drafts (`0.0005`/decimals/cleared/negative) with min/max/step validation, and Settings dynamically rendering every schema setting (including `off`).
- **Sidebar global search**: search runs by name, model, dataset or notes, plus models, datasets, model assets and papers, with direct links; `Ctrl/⌘ + L` focuses the search field.
- **Multi-user and permissions**: admin/researcher/viewer roles; the first visit creates an administrator; add users, change roles, deactivate accounts, and reset passwords; runs show their creator and viewers cannot modify platform data; shared Orca APIs/proxy/UI tabs, model-package import/doctor, and `retry_agent_task` (creator or admin only) are admin/owner guarded. Login failures use an IP + username sliding-window limiter (default 5 failures in 15 minutes, 15-minute lockout, returning 429 + `Retry-After`); login, account, and user-management pages show a shared password hint; password changes, MFA enable/disable, and admin resets revoke the user's other sessions while keeping the current one; `last_seen_at` writes are throttled to 300 seconds. OIDC binds existing accounts by email only when `email_verified=true`, no longer auto-binds by username, never stores unverified emails, and keeps subject reuse.
- **Audit logs**: admins open Audit logs from the team menu; login, logout, page-data reads (GET), and all write requests (POST/PUT/PATCH/DELETE) record user, role, path, result, IP, duration, and timestamp; repeated GETs for the same user/path/query within 5 minutes are merged; audit detail query parameters containing token/api_key/password/etc. are redacted to `***`; total counts use SQL `count()`; frontend uncaught errors are recorded with `kind=client_error`.

## Current status

Implemented and verified:

- Dataset ingestion, versioning, class statistics, previews; GT/cube spatial-size mismatches are rejected; non-contiguous GT class IDs map to contiguous internal labels (`class_counts` keeps original IDs; class names/confusion matrices/inference align).
- Split methods (ratio, per-class fixed count, manual per-class counts, reference protocol, predefined masks), content fingerprints, and `.npz` persistence; split labels map sorted class IDs to contiguous internal labels.
- Training for six native models: SVM, MLP, 1D-CNN, 2D-CNN, 3D-CNN, HybridSN; min-max/PCA fit only on train-split labeled pixels and are stored in checkpoint/config/summary/environment; test split evaluated once on the final model while validation runs every epoch; AA averages only support>0 classes; native params are validated server-side.
- OA/AA/Kappa, per-class accuracy/F1/support, confusion matrices, checkpoints, and classification maps; PyTorch checkpoints load with `weights_only=True`, SVM joblib rejects imported/untrusted sources; inference accepts an optional `split_id` (standard test metrics when present, otherwise only `full_scene_metrics` reference); legacy checkpoints without transforms are marked `legacy_refit`/`legacy_warning`.
- Checkpoint-based inference for native PyTorch models and SVM (scikit-learn/joblib); all native models write `capabilities.inference=true`.
- Single-run and multi-seed run groups, queueing, cancellation, retry, and live logs (SSE); conditional-UPDATE scheduler claims/terminal protection and state-guarded cancel/retry/delete; runs list uses `selectinload`.
- Comparison preview/saving/export with `runs`/`groups` params, group selection/preview, saved-comparison panel, error/loading states; unified `ErrorState`, busy/error handling and permission guards; `ParamField` numeric drafts with min/max/step validation; Settings renders all schema settings dynamically including `off`; DatasetDetail version selector/edit dialog/split presets; Models/ModelDetail doctor dialog; ModelAssets detail/notes editing; Agent `?tab=` deep links and admin-only Orca gating; Benchmark DateRangePicker.
- Local authentication and roles (admin/researcher/viewer), login failure rate limiting, password hints, and `last_seen_at` write throttling; TOTP MFA with recovery codes, OIDC SSO (PKCE/JWT verification, email binding only with `email_verified=true`, no username auto-binding, optional auto-create users/admin group mapping), personal API tokens (`hsi_pat_...`, validated/canonicalized `read`/`write`/`agent` scopes, default `read,write`, expiry/revoke/Bearer; MCP and the model gateway require `agent`); password changes/MFA enable-disable/admin resets revoke other sessions (current kept).
- Security headers/CSP/HSTS, trusted proxies, general API rate limiting (`import-bundle` upload bucket, probes exempt), storage/concurrency quotas (in-process lock) and `GET /api/auth/quota`; safe file response types/attachment/`nosniff` and filename sanitization; request ID, structured JSON logs, `/metrics`, `/api/health/live|ready`, `/livez`/`/readyz` (503 on DB/object-store failure, no secret leakage), `/api/health/detailed` (with `status`), alert webhook, client error reporting; API v1 alias (`/api/v1/...` rewrite and `X-API-Version: v1`).
- Personal API configuration and isolated billing (Fernet encryption, masked key, multiple providers, reference pricing, currency, monthly budget, atomic budget reservation/failure release, usage ledger, admin billing overview; `HISPLATFORM_AGENT_SECRET_KEY` read via Settings with env precedence); paper/dataset/model/run AI workflow actions; platform-native agent chat with controlled tool loop (`var/` allows only `var/model_packages` and task dirs, sensitive suffixes/names rejected, read-only CLI by default, task-kind-controlled writes, sanitized ZCode/Orca subprocess env); task queue atomically claims queued->running, requeues attempts<2 on restart, marks exhausted failed, `retry_agent_task` creator/admin only; external agent access: `POST /api/mcp` (Streamable HTTP JSON-RPC 2.0, 121 OpenAPI-schema semantic tools + 3 discovery/generic tools covering all `/api` REST, in-process ASGI forwarding reusing roles/quotas/rate limits/audit, Orca tools admin-only), `sdk/hsi_mcp.py` stdio bridge, personal OpenAI-compatible model gateway (`/api/agent/gateway/v1/models`, `/chat/completions`, streaming/tool passthrough/budget and ledger), `GET /api/agent/external/config`, and the frontend "External agent" segment; shared Orca APIs/proxy/WebSocket/tab admin-only.
- Disk watermark monitoring/alerts, SQLite/object-storage backup and restore (`HISPLATFORM_BACKUP_BASE`/`--keep`; backup cross-checks DB object references; restore refuses API/Worker processes, Worker lock/PID, `queued/starting/running/cancelling` runs and tmux, stages/verifies/swaps local objects, aborts before DB changes on snapshot failure, MinIO rollback best-effort), consistency inspection, retention cleanup; AES-256-GCM object-storage encryption at rest (HISENC1, enabled by default, backward-compatible plaintext reads); per-user run completion/failure webhook (SSRF guard, redirects disabled, optional `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS` allowlist) and SMTP email notifications.
- Alembic migrations (`0001`–`0005`, 47 ORM business tables) with legacy-database compatibility; benchmark matrix/leaderboard grouped by model + dataset version + split fingerprint + protocol, excluding imported runs and supporting version/fingerprint/method/protocol/`val_is_train` filters plus CSV/Markdown/LaTeX export; parameter sweeps (server-side native/external validation), experiment bundle zip export/import (with `environment.json`); classification-map zoom/pan/overlay, GeoTIFF export, pixel spectral curve, split map PNG.
- Optional independent Worker (`python -m hsi_platform.worker`, `var/worker.lock` mutex) and LB/PostgreSQL extension templates; dashboard activity date SQL dialect-aware for SQLite/PostgreSQL; `restore.sh` Worker/queued/object protections.
- Frontend vitest tests and coverage gates (15 test files / 172 tests; statements/branches/functions/lines 94.86/88.42/98.03/95.83), OpenAPI contract snapshot (118 paths / 193295 bytes), deployment templates (`deploy/`, systemd `UMask=0077` and tightened install permissions, release test gate) and `sdk/` SDK/CLI/MCP stdio bridge.
- Current local database: `alembic_version=0005`, 48 SQLite tables (47 ORM business tables + `alembic_version`); `/api/health`, `/api/health/live`, `/api/health/ready`, `/api/health/detailed`, and `/metrics` were verified after startup (a disk warning level only reports status and does not affect endpoint availability).
- Current verification chain: synthetic dataset → split → native MLP training → metrics/checkpoints/classification map → inference; API endpoints respond; 262 backend pytest cases (37 test files; all pass when run file-by-file, full single-process summary was interrupted by external SIGKILL), 15 frontend test files / 172 tests pass; frontend TypeScript build, lint (0/0), tests and coverage thresholds pass; UI smoke 22 pages/scenarios pass. Verification used isolated test databases/object directories; this documentation pass did not run training or modify data.

In progress / not finished:

- **External model adapters**: 19 external models are registered from `adapters/*.yaml` (CSPT/CSPT2, WD-SSMamba, six NoCode variants, DGFNet, SSEFN, HGTFN, SCMT, CSCANet, DBMGNet, SpectralFormer, SS-Mamba, Mamba-in-Mamba, IEEE TGRS GCN). All 25 models pass environment doctor (GCN uses the TensorFlow-compatible venv `$HOME/lab/.venvs/compare_tf`); all 19 external models have completed real one-epoch smoke runs on PaviaU, including CSPT, CSPT2, WD-SSMamba, six NoCode variants, DGFNet, SSEFN, HGTFN, SCMT, CSCANet, DBMGNet, SpectralFormer, SS-Mamba, Mamba-in-Mamba and GCN (CPU); native MLP/1D-CNN are also validated. Capability gaps (no checkpoint/map) are recorded in the model catalog. External inference is only an extension point today: none of the 19 adapters sets `inference.entry` (`capabilities.inference` is still false), so each model needs an `inference:` configuration and real-model verification; external adapters do not yet uniformly consume platform splits (split alignment and inference-entry configuration remain roadmap items).
- **External model capability differences**: CSPT2/SCMT/SpectralFormer/SS-Mamba have no checkpoint; CSPT/CSPT2/NoCode have no classification map; DBMGNet is log-only; the model library marks capabilities instead of inventing artifacts.
- **Automated tests**: backend pytest has **262** tests across 37 files (new `tests/test_security_ops_hardening.py` 16 cases plus `tests/test_personal_agent.py` task-kind/restart-requeue tests; updated training/dataset/benchmark/SVM/external-inference/backup/OIDC/audit tests; passed by file-by-file runs, while the single-process summary was interrupted by external SIGKILL); the frontend has **15 vitest files with 172 tests** (new `lib/compare.test.ts`, `lib/params.test.ts`) passing `npm run test:coverage` (statements/branches/functions/lines 94.86/88.42/98.03/95.83); lint 0 errors/0 warnings, build passes; OpenAPI snapshot 118 paths / 193295 bytes; UI smoke 22 pages/scenarios pass. Coverage includes the unified 5 GB upload limit, paper-archive count limit, ingestion (ZIP/TAR uploads, nested extraction, GT-size rejection, non-contiguous class mapping, cache manifest/sha256 validation), split fingerprints, native training (train-only preprocessing, final-only test, AA, safe checkpoint loading), API behavior, external adapters, Docker sandbox construction/arg filtering, model-package import/doctor permission isolation, the paper library (archives, deduplication, partition/keyword filters, full-text and fuzzy search), the knowledge graph/Obsidian export, auth security (MFA, OIDC verified-email/no-username-binding, token scopes, session revocation, webhook SSRF, safe file responses), inspection, migrations (0001–0005), retention, SVM/external inference (`split_id` scope, legacy markers, joblib trust checks), OpenAPI contract, personal API encryption/billing/atomic budget/workflows, platform-native agent (sensitive paths/CLI/env sanitization/task queue restart recovery), external agent config/model gateway/MCP full catalog/generic REST request/stdio bridge, benchmark grouping by version/split/protocol, sweeps, bundles, visualization APIs, notifications, storage encryption, Worker/lock, SDK/CLI, security headers/trusted proxies/request ID/JSON logs/metrics/alert webhook/client error reporting, general rate limiting and storage/concurrency quotas, backup cross-check/restore protection, systemd permissions and release gate. CI runs backend pytest (coverage gate 55%) + OpenAPI contract check, frontend lint/test/coverage/build, and a Playwright UI smoke E2E job (22 pages/scenarios including `/benchmark` and `/agent`; isolated temp root + `auth_disabled` + local storage, uploads `var/ui-smoke`). Tests use `HISPLATFORM_ROOT_DIR` to isolate databases, objects, caches, logs and temp directories and never write the real `data/tmp`.
- **Schema migrations and legacy tables**: Alembic is wired in (`alembic.ini` + `migrations/`, migrations `0001`–`0005`, 47 ORM business tables; current local database has `alembic_version=0005`, 48 SQLite tables including `alembic_version`). `db.py init_db` runs `upgrade head` on an empty database, `create_all` + historical-column/index repairs + `stamp 0001` then `upgrade head` on a legacy database without `alembic_version`, and `upgrade head` when a revision is already recorded. A legacy local database may still contain unmanaged tables outside the ORM (such as historical empty `agent_sessions` and `agent_messages` tables), or unreferenced/missing FileRecords and orphan objects: the first upgrade does not delete those tables or objects, and the consistency check reports them; `--fix` only removes unreferenced FileRecords whose objects are missing, so legacy tables and orphan objects need manual review.
- **Orca vs. platform agent/personal API/external agent boundary**: the embedded Orca tab remains an administrator-maintained shared desktop runtime on the server (admin-only; APIs/proxy/WebSocket return 403/1008 to non-admins) with separate runtime accounts and billing; the platform-native agent, AI workflows and external-agent personal model gateway use the user's personal API and bill the personal ledger, and background automatic tasks use the creator's personal API when configured, otherwise fall back to ZCode. Agents installed on users' own machines (Orca/Claude Code/Codex/OpenCode, etc.) call platform MCP and the optional gateway with personal API tokens and are not part of the server-side shared Orca runtime; MCP Orca tools and model-package import/doctor are admin-only, and `retry_agent_task` is creator-or-admin.
- **Agent tools and background tasks**: the platform-agent tool loop allows only whitelisted writes (`adapters/`, `vendor/models/`, `var/model_packages/`, task directories) and a restricted whitelisted CLI (`var/` denied except `var/model_packages` and task work dirs; sensitive suffixes/names and symlink escapes rejected); it does not bypass platform permission/quota controls. Background automatic tasks may still use the ZCode runtime (sanitized environment). Task queue claims are atomic (`queued->running`), restart requeues running tasks with `attempts<2`, and marks exhausted tasks failed.
- **External agent access boundaries**: the model gateway only supports OpenAI Chat Completions style (`/models`, `/chat/completions`; no Anthropic/Google translation, and no `/responses` or embeddings endpoints yet); when an agent talks directly to its own model provider, cost stays at the provider and the platform ledger records only MCP tool calls/audit, not those model tokens; MCP exposes 121 OpenAPI-schema semantic tools plus generic REST discovery/invocation covering every platform function (admin endpoints enforce admin role and return 403 otherwise; Orca tools, model-package import/doctor are admin-only; transport-only exclusions for SSE event streams, unbounded `/api/files` downloads and full large bundles remain available through SDK/CLI/REST); the stdio bridge needs Python and the repository script on the user's machine, or use remote HTTP MCP; auth uses a personal API token Bearer header with no OAuth dynamic client registration; embedded Orca remains an admin-only shared runtime. See [docs/external-agent.md](docs/external-agent.md).
- **Shared workspace and file boundaries**: the platform is a shared lab workspace: resources are team-shared, role permissions control reads/writes, file downloads require login and follow safe response policies, and destructive operations follow the implemented admin/owner rules. Database-level multi-tenant RLS is still not enabled.
- **Personal API and storage encryption keys**: API keys depend on `HISPLATFORM_AGENT_SECRET_KEY` (Settings reads process env/`.env`, env wins) or the auto-generated `var/agent-llm.key` (mode 600) for decryption; object-storage encryption depends on `HISPLATFORM_STORAGE_ENCRYPTION_KEY` or auto-generated `var/storage-encryption.key` (mode 600); database backups do not include these keys, so back them up separately and keep them consistent; losing the storage encryption key means encrypted objects cannot be recovered; backup output is decrypted plaintext unless the backup volume/disk is encrypted; database-file encryption at rest still relies on OS/infrastructure disk encryption.
- **Quota accounting boundary**: model-package import (admin-only) checks storage quota by size (413 when exceeded), but files extracted under `var/model_packages/` are not registered as FileRecords and are not counted in current usage yet; legacy shared datasets/papers without an owner are not charged to personal quotas.
- **Single-machine default and scaling boundaries**: the default deployment still targets a single Linux host (one uvicorn process + in-process scheduler/retention/alert threads + SQLite + local/MinIO object storage); the optional independent Worker, nginx load balancer (use `/api/health/live`/`ready` probes) and PostgreSQL extra are provided as templates and documentation ([docs/scaling.md](docs/scaling.md)), and multi-node/PostgreSQL requires staging verification first. It remains a single worker (`var/worker.lock` prevents same-host duplicates), SQLite single-writer, no database-level multi-tenant RLS, no cloud autoscaling; Orca multi-node requires sticky sessions; rate limits/quota lock/budget reservations are per-process.
- **Not yet implemented roadmap**: active learning, K-fold/grouped/spatial cross-validation, uncertainty/calibration, SNV/SG/MSC/band-selection preprocessing chains, external-adapter unified split alignment, training resume/full data+code bundle snapshots, richer metrics/significance tests.
- **Not executed in a live environment**: real systemd/nginx installation and external OIDC/SMTP live flows were not executed in this environment (mock/unit tests only); verify on the target environment before production use.

## Architecture

```text
Browser
  │  React SPA (frontend, React 19/Vite 8/Tailwind 4/BoardUI, lazy routes + ErrorBoundary)
  ▼
FastAPI (backend/hsi_platform)
  ├─ Middleware chain: API v1 alias (X-API-Version: v1) → observability/security headers/trusted proxy → CORS → rate limit → audit
  ├─ SQLite (var/hsi.db): metadata, parameters, metrics, indexes (managed by Alembic migrations 0001–0005)
  ├─ MinIO (bucket: hsi-platform) / local object store: datasets, splits, checkpoints, maps, logs; AES-256-GCM chunked streaming encryption (HISENC1, enabled by default)
  ├─ Optional independent Worker (python -m hsi_platform.worker, var/worker.lock mutex): scheduler/agent tasks/retention/alerts
  │    └─ Embedded in the API process by default (HISPLATFORM_EMBEDDED_SCHEDULER=true):
  │         ├─ RunScheduler: queue, concurrency, GPU choice, cancellation, parameter sweeps
  │         ├─ RetentionWorker: runs at startup and cleans up every 6 hours
  │         └─ AlertWorker: periodic disk/object-store/DB checks + alert webhook
  ├─ Auth and accounts: session cookie, MFA (TOTP/recovery codes), OIDC SSO (PKCE/JWT), API tokens (hsi_pat_..., read/write/agent scopes)
  ├─ Personal API / LLM client (services/agent/llm_*): encrypted config, usage ledger, budget control
  ├─ External agent access: POST /api/mcp (Streamable HTTP / 121 semantic + 3 discovery/generic tools, in-process ASGI forwarding) and /api/agent/gateway/v1/* (OpenAI-compatible gateway/personal ledger; services/agent/llm_gateway.py, api/mcp.py)
  ├─ Platform-native agent (services/agent/personal_agent.py): DB-backed sessions/messages, JSON-Action tool loop, personal API billing
  ├─ Workflow agent (services/agent/workflows.py): paper/dataset/model/run AI actions
  ├─ Benchmarks/bundles/visualization/notifications/encryption (services/benchmarks.py, repro.py, visualization.py, notifications.py, storage_crypto.py)
  └─ runner (python -m hsi_platform.runner, inside tmux session hsi-run-<id>)
       ├─ native training/inference (training/, PyTorch and SVM joblib)
       └─ external model subprocess (services/runner_external.py + adapters/*.yml, optional inference entry; Docker sandbox by default)
```

See [docs/architecture.md](docs/architecture.md) for the full component description, data flows, the 47-table 3NF schema, and deployment boundaries; see [docs/external-agent.md](docs/external-agent.md) for external agent access, MCP tools and the personal model gateway; see [docs/deployment.md](docs/deployment.md) for server deployment; see [docs/scaling.md](docs/scaling.md) for multi-node/independent Worker/load-balancing and scaling boundaries. The architecture document is currently in Chinese.

## Directory layout

```text
HISplatform/
├── backend/hsi_platform/
│   ├── main.py                 # FastAPI app, static frontend, SPA fallback, background workers
│   ├── config.py               # pydantic-settings (HISPLATFORM_*, security/observability/rate-limit/quota/backup/encryption/OIDC/notifications/Worker settings)
│   ├── db.py                   # SQLite engine, sessions, PRAGMAs, Alembic init/legacy repair
│   ├── models.py               # SQLAlchemy 3NF models (47 tables)
│   ├── schemas.py              # request/response models
│   ├── runner.py               # per-run subprocess entry point (training/inference dispatch)
│   ├── worker.py               # independent Worker entry point (python -m hsi_platform.worker)
│   ├── catalog.py              # known datasets and class names
│   ├── data/reference_protocols.json
│   ├── api/                    # system/datasets/models/runs/groups/comparisons/papers/knowledge/auth/users/agent/mcp (api/mcp.py)/observability/benchmarks/visualization routes
│   ├── services/               # object store, ingest, splits, queue, adapters, papers, knowledge, agent (services/agent/llm_gateway.py, llm_*/workflows/personal_agent), mfa, oidc, notifications, visualization, benchmarks, repro, storage_crypto, worker_lock, observability, rate_limit, quotas, maintenance, retention
│   └── training/               # native models, pipeline, trainer, inference, metrics
├── frontend/
│   ├── components/             # BoardUI free components (source-owned), agent page components (ExternalAgentPanel etc.)
│   ├── pages/                  # Dashboard/Datasets/Models/Papers/Knowledge/Agent/Benchmark/Runs/NewRun/Compare/...
│   ├── lib/                    # REST + SSE client, agent-chat, external-agent, benchmark, compare, params, visualization, error-reporting, llm formatters, storage/formatters
│   ├── src/                    # AppFrame layout, auth (MFA/OIDC/mfa-policy + tests), charts, runs table, ErrorState, DiskWarning, ErrorBoundary, ExternalAgentPanel, compare/datasets/models dialogs & panels, MFA/token/notification/map/spectral-curve/split-map components, UI helpers
│   ├── scripts/ui-smoke.mjs    # Playwright UI verification (22 pages/scenarios including /benchmark and /agent)
│   ├── styles/globals.css      # BoardUI design tokens
│   ├── vitest.config.ts        # vitest config (npm test; npm run test:coverage with coverage thresholds)
│   └── vite.config.ts          # dev port 5174, proxy /api -> 127.0.0.1:8010; chunk splitting
├── sdk/                        # Python SDK (HSIClient/HSIClientError), CLI (hsi_client.py), MCP stdio bridge (hsi_mcp.py, README.md)
├── adapters/                   # external model YAML adapters (point at vendored source)
├── vendor/models/              # source snapshots of the 19 external models (no data/weights/outputs)
├── deploy/
│   ├── install-systemd.sh      # installs systemd/logrotate/optional nginx/--with-worker (--dry-run etc.)
│   ├── systemd/                # hisplatform.service / backup service / timer / worker unit / API worker drop-in templates
│   ├── nginx/                  # hisplatform.conf.in (TLS reverse proxy) and hisplatform-lb.conf.in (load balancing)
│   ├── logrotate/              # hisplatform.in (var/logs/*.log rotation)
│   ├── docker/model-runner/    # external model runtime Dockerfile (Docker sandbox by default)
│   └── README.md               # deployment template notes
├── alembic.ini                 # Alembic config (database URL resolved from config.py)
├── migrations/                 # Alembic scripts (0001–0005, 47 ORM business tables)
├── scripts/                    # env, MinIO, start/stop, ingest, backup/restore, check_consistency, export_openapi
├── scripts/README.md           # script index and usage
├── tests/                      # pytest automated tests (37 files, 262 tests)
├── .github/
│   ├── workflows/ci.yml        # CI: backend pytest+coverage + OpenAPI check; frontend lint/test/build; Playwright E2E
│   ├── workflows/security.yml  # CodeQL (python/js-ts) + PR Dependency Review
│   ├── workflows/release.yml   # v* tag builds Python dist + frontend-dist.tar.gz and publishes a Release
│   ├── dependabot.yml          # pip/npm/github-actions/docker dependency updates
│   └── constraints.txt         # pinned key package versions for CI
├── docs/
│   ├── architecture.md         # architecture, data flows, 3NF tables, security/observability/personal API, deployment
│   ├── deployment.md           # server deployment guide (systemd/nginx/TLS/backup/monitoring/troubleshooting)
│   ├── scaling.md              # multi-node, independent Worker, load balancing, PostgreSQL and scaling boundaries
│   ├── external-agent.md       # external agent access, token scopes, MCP tools, personal model gateway and troubleshooting
│   ├── backup-restore.md       # backup, restore, consistency inspection and key backup notes
│   ├── model-matrix.md         # model readiness and capability matrix
│   ├── openapi.json            # OpenAPI contract snapshot (118 paths / 193295 bytes)
│   └── report/                 # group meeting report (Chinese): outline, screenshots, diagrams
├── 日志/                       # numbered work logs (Chinese)
├── var/                        # runtime data (gitignored, including backups/, objects/, agent-llm.key, storage-encryption.key, worker.lock)
├── data/
│   ├── dataset/                # project-local dataset copies (gitignored)
│   ├── literature/             # local model-paper PDFs (gitignored)
│   └── tmp/, cache/            # upload staging/cache
├── CHANGELOG.md                # changelog (Keep a Changelog)
├── pyproject.toml
├── environment.txt
└── README.md / README.zh-CN.md
```

`var/`, `data/tmp/`, `.env`, `*.db`, `frontend/dist/`, and `node_modules/` are gitignored and must not be committed; `var/agent-llm.key`, `var/storage-encryption.key` and their corresponding env keys must be backed up separately and never committed.

## Quick start

### Prerequisites

- Linux x86_64.
- Conda (scripts assume `~/miniconda3`).
- Node.js 22+ and npm (current environment: Node 22.20.0, npm 10.9.3).
- Optional NVIDIA GPU; the platform falls back to CPU.
- `tmux` (default runner mode; falls back to a plain subprocess if unavailable).
- Network access to the MinIO download site, or a local `var/bin/minio`; local object storage is also supported.

### 1. Clone and configure

```bash
git clone https://github.com/STEYZJ/HISplatform.git
cd HISplatform
cp .env.example .env
```

Edit `.env` and confirm:

- `HISPLATFORM_MINIO_*`: MinIO endpoint, bucket, and credentials. Replace example credentials outside local use.
- `HISPLATFORM_DATASET_SOURCE_ROOT`: project-local dataset root, default `data/dataset`.
- `HISPLATFORM_EXTERNAL_REPOS_ROOT`: external model repository root.
- `HISPLATFORM_API_PORT`: 8010 in the example.
- `HISPLATFORM_DATABASE_URL`: defaults to `sqlite:///var/hsi.db`.

The local `.env` contains environment-specific external data paths and is gitignored. Do not commit it.

### 2. Create the Python environment

```bash
bash scripts/setup_env.sh
```

The script:

- clones the existing `HIS_test` conda environment to `hsi-platform` if needed;
- installs the package with `pip install -e ".[dev]"`;
- checks PyTorch/CUDA;
- runs `npm install` if `frontend/node_modules` is missing.

If `HIS_test` does not exist, create the environment manually:

```bash
conda create -n hsi-platform python=3.10 -y
conda activate hsi-platform
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Exact versions are recorded in [environment.txt](environment.txt).

### 3. Install and start MinIO

```bash
bash scripts/setup_minio.sh
```

The script downloads the MinIO binary to `var/bin/minio`. `scripts/start.sh` starts MinIO automatically:

- S3 endpoint: `127.0.0.1:9000`
- Console: `127.0.0.1:9001`
- Data directory: `HISPLATFORM_MINIO_DATA_DIR`, default `var/minio-data` inside the project (gitignored)

To use the local object store instead:

```bash
HISPLATFORM_STORAGE_BACKEND=local
```

Objects are then stored under `var/objects/`.

### 4. Ingest datasets

Datasets are read from the project-local `data/dataset/` (gitignored, not distributed with the repository). Copy the original dataset tree once:

```bash
mkdir -p data
rsync -a --exclude='.git' ../lab/Mamba_test/dataset/ data/dataset/
```

You can point `HISPLATFORM_DATASET_SOURCE_ROOT` elsewhere, but the platform never writes back to that directory.

```bash
source ~/miniconda3/etc/profile.d/conda.sh
conda activate hsi-platform
python scripts/ingest_all_datasets.py
```

Common options:

```bash
python scripts/ingest_all_datasets.py --source ../path/to/datasets
python scripts/ingest_all_datasets.py --only Indian_pines PaviaU
python scripts/ingest_all_datasets.py --force
```

You can also use “Datasets → Ingest from source root” or upload files in the UI.

### 5. Start the platform

```bash
bash scripts/start.sh
```

The script activates the conda environment, loads `.env`, starts MinIO, builds the frontend if `frontend/dist/index.html` is missing, starts uvicorn, and waits for `/api/health`.

Open:

- UI: <http://127.0.0.1:8010>
- API docs: <http://127.0.0.1:8010/api/docs>
- Health: <http://127.0.0.1:8010/api/health>

Stop:

```bash
bash scripts/stop.sh
```

### Development mode

```bash
bash scripts/dev.sh
```

It starts MinIO, Vite on 5174, and uvicorn with `--reload` on 8010. If you change `HISPLATFORM_API_PORT`, update the Vite proxy as well.

### Manual backend start

```bash
source ~/miniconda3/etc/profile.d/conda.sh
conda activate hsi-platform
uvicorn hsi_platform.main:app --host 127.0.0.1 --port 8010
```

If the package is not installed editable:

```bash
PYTHONPATH=backend uvicorn hsi_platform.main:app --host 127.0.0.1 --port 8010
```

### Server deployment

For lab/production servers, prefer the systemd + nginx templates and installer under `deploy/` instead of running `scripts/start.sh` long-term:

```bash
# Preview rendered files (does not write /etc or require root)
bash deploy/install-systemd.sh --dry-run

# Install (requires root; add --with-nginx, --with-worker, --server-name, --ssl-cert/--ssl-key as needed)
sudo bash deploy/install-systemd.sh --with-nginx --with-worker --server-name <domain-or-IP> \
  --ssl-cert <cert-path> --ssl-key <key-path>
```

See [docs/deployment.md](docs/deployment.md) for prerequisites, TLS, firewall, upgrades/rollback and troubleshooting, [docs/scaling.md](docs/scaling.md) for multi-node/independent Worker/load-balancer/PostgreSQL guidance, and [deploy/README.md](deploy/README.md) for template placeholders. `--with-worker` also installs the independent Worker unit and sets the API's `HISPLATFORM_EMBEDDED_SCHEDULER` to `false`.

### Backup, restore, and consistency inspection

```bash
# Back up SQLite and object storage to var/backups/<UTC timestamp>/ (or HISPLATFORM_BACKUP_BASE)
bash scripts/backup.sh
# Keep the latest 7 timestamp backups (only YYYYMMDDTHHMMSSZ dirs; skips pre-restore-*)
bash scripts/backup.sh --keep 7

# Stop the platform before restoring; restore refuses API/Worker processes, Worker lock/PID, queued/active runs or tmux sessions
bash scripts/stop.sh
bash scripts/restore.sh var/backups/<UTC timestamp>

# Read-only inspection (--json for machine-readable output; --fix only removes unreferenced FileRecords with missing objects)
python scripts/check_consistency.py
python scripts/check_consistency.py --json

# Preview retention cleanup (expired audit events, data/tmp, old logs, terminal-run work dirs)
python -m hsi_platform.cli prune --dry-run
```

See [docs/backup-restore.md](docs/backup-restore.md) for detailed steps, `manifest.json` validation, pre-restore snapshots, local/MinIO differences, `--fix` risks and API key backup notes. The retention worker runs once at API startup and every 6 hours afterwards; defaults are listed under Configuration. Backups exclude `.env`, credentials, personal API encryption keys (`HISPLATFORM_AGENT_SECRET_KEY` / `var/agent-llm.key`) and the object-storage encryption key (`HISPLATFORM_STORAGE_ENCRYPTION_KEY` / `var/storage-encryption.key`), which must be backed up separately; with object-storage encryption enabled, backup output is decrypted plaintext unless the backup volume/disk itself is encrypted.

## Configuration

Configuration comes from `.env` and `HISPLATFORM_*` environment variables, which override `config.py` defaults.

| Variable | Default/example | Purpose |
| --- | --- | --- |
| `HISPLATFORM_DATABASE_URL` | `sqlite:///var/hsi.db` | SQLite database URL |
| `HISPLATFORM_STORAGE_BACKEND` | `minio` | `minio` or `local` |
| `HISPLATFORM_MINIO_ENDPOINT` | `127.0.0.1:9000` | MinIO S3 endpoint |
| `HISPLATFORM_MINIO_ACCESS_KEY` | local example value | MinIO access key; never commit real credentials |
| `HISPLATFORM_MINIO_SECRET_KEY` | local example value | MinIO secret key; never commit real credentials |
| `HISPLATFORM_MINIO_BUCKET` | `hsi-platform` | Object bucket |
| `HISPLATFORM_MINIO_SECURE` | `false` | Use HTTPS |
| `HISPLATFORM_MINIO_DATA_DIR` | `var/minio-data` | MinIO data directory inside the project (gitignored) |
| `HISPLATFORM_DATASET_SOURCE_ROOT` | `data/dataset` | Project-local dataset root (gitignored) |
| `HISPLATFORM_EXTERNAL_REPOS_ROOT` | relative path | External model repository root |
| `HISPLATFORM_MAX_CONCURRENT_RUNS` | `1` | Concurrent runs; keep 1 for SQLite |
| `HISPLATFORM_DEFAULT_DEVICE` | `auto` | Default device |
| `HISPLATFORM_RUNNER_MODE` | `tmux` | `tmux` or `process`; tmux survives disconnects |
| `HISPLATFORM_TMUX_SESSION_PREFIX` | `hsi-run` | tmux session name prefix |
| `HISPLATFORM_AUTH_SESSION_DAYS` | `7` | Login session lifetime in days |
| `HISPLATFORM_AUTH_COOKIE_SECURE` | `false` | Set `true` for HTTPS deployments |
| `HISPLATFORM_SECURITY_HEADERS_ENABLED` | `true` | Enable security headers (X-Content-Type-Options/X-Frame-Options/Referrer-Policy/Permissions-Policy/COOP/CSP/HSTS) |
| `HISPLATFORM_CONTENT_SECURITY_POLICY` | built-in default | Override the default CSP; `/orca*` paths automatically skip CSP |
| `HISPLATFORM_HSTS_ENABLED` | `true` | Send HSTS under HTTPS or `X-Forwarded-Proto: https` |
| `HISPLATFORM_CORS_ORIGINS` | `[]` | JSON array of allowed CORS origins; keep empty for same-origin/dev proxy |
| `HISPLATFORM_TRUSTED_PROXIES` | `""` | Comma-separated trusted proxy IP/CIDR; trust `X-Forwarded-For`/`X-Real-IP` only when matched; use `127.0.0.1` for same-host nginx |
| `HISPLATFORM_ACCESS_LOG_ENABLED` | `true` | Emit access logs (query string excluded) |
| `HISPLATFORM_LOG_JSON` | `false` | Emit single-line JSON structured logs with request_id |
| `HISPLATFORM_METRICS_ENABLED` | `true` | Enable Prometheus `/metrics` (404 when disabled) |
| `HISPLATFORM_METRICS_TOKEN` | `""` | `/metrics` token; empty allows loopback only, non-empty requires `Authorization: Bearer` (query `?token=` is not accepted) |
| `HISPLATFORM_ALERT_WEBHOOK_URL` | `""` | Alert webhook; empty logs only and sends no external request |
| `HISPLATFORM_ALERT_CHECK_INTERVAL_SECONDS` | `60` | Background alert check interval in seconds |
| `HISPLATFORM_ALERT_MIN_INTERVAL_SECONDS` | `300` | Minimum resend interval per alert type/level in seconds |
| `HISPLATFORM_RATE_LIMIT_ENABLED` | `true` | General API rate limit master switch |
| `HISPLATFORM_API_RATE_LIMIT_PER_MINUTE` | `600` | `general` bucket per-minute limit; 0 disables the bucket |
| `HISPLATFORM_HEAVY_RATE_LIMIT_PER_MINUTE` | `60` | `heavy` (non-GET writes) bucket per-minute limit; 0 disables the bucket |
| `HISPLATFORM_UPLOAD_RATE_LIMIT_PER_MINUTE` | `30` | `upload` (upload/import, including `/api/runs/import-bundle`) bucket per-minute limit; 0 disables the bucket |
| `HISPLATFORM_USER_STORAGE_QUOTA_GB` | `0` | Per-user storage quota in GB (0 unlimited); 413 when exceeded; model packages not counted in usage yet |
| `HISPLATFORM_MAX_ACTIVE_RUNS_PER_USER` | `0` | Max active runs per user (queued/starting/running/cancelling; 0 unlimited); 429 when exceeded |
| `HISPLATFORM_AGENT_SECRET_KEY` | `""` | Fernet key source for personal API keys and MFA; read via Settings from process env/`.env` (env wins); empty uses/generates `var/agent-llm.key` (mode 600), back up separately |
| `HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS` | `""` | Comma-separated allowlist of hosts/IPs/CIDRs for personal API base URLs that resolve to loopback/private/reserved addresses; SSRF targets are denied by default and only local gateways need this |
| `HISPLATFORM_MODEL_RUNTIME` | `docker` | External model runtime; default `docker` sandbox, `host` is the trusted fallback |
| `HISPLATFORM_EMBEDDED_SCHEDULER` | `true` | Whether the API process embeds scheduler/agent tasks/retention/alerts; `false` requires independent `python -m hsi_platform.worker` |
| `HISPLATFORM_STORAGE_ENCRYPTION_ENABLED` | `true` | Enable AES-256-GCM chunked streaming encryption (HISENC1) for object-store writes; legacy plaintext objects remain readable |
| `HISPLATFORM_STORAGE_ENCRYPTION_KEY` | `""` | Object-storage encryption key source; empty uses/generates `var/storage-encryption.key` (mode 600); losing it loses encrypted objects, back up separately |
| `HISPLATFORM_MFA_ISSUER` | `HISplatform` | Issuer name displayed in authenticator apps for TOTP MFA |
| `HISPLATFORM_OIDC_ENABLED` | `false` | Enable OIDC SSO |
| `HISPLATFORM_OIDC_PROVIDER_NAME` | `SSO` | Provider/SSO button display name on the login page |
| `HISPLATFORM_OIDC_ISSUER` | `""` | OIDC issuer URL |
| `HISPLATFORM_OIDC_CLIENT_ID` | `""` | OIDC client ID |
| `HISPLATFORM_OIDC_CLIENT_SECRET` | `""` | OIDC client secret; keep only in local environment/restricted credential files, never commit |
| `HISPLATFORM_OIDC_REDIRECT_URI` | `""` | OIDC callback URL (must match provider registration) |
| `HISPLATFORM_OIDC_SCOPES` | `openid profile email` | OIDC scopes (space-separated) |
| `HISPLATFORM_OIDC_AUTO_CREATE_USERS` | `true` | Whether first OIDC login automatically creates a platform user |
| `HISPLATFORM_OIDC_DEFAULT_ROLE` | `researcher` | Default role for auto-created OIDC users (researcher/viewer/admin) |
| `HISPLATFORM_OIDC_ADMIN_GROUP` | `""` | Optional: comma-separated groups that map to admin when present in the groups claim |
| `HISPLATFORM_SMTP_HOST` | `""` | SMTP host for run completion/failure email notifications; empty disables email |
| `HISPLATFORM_SMTP_PORT` | `587` | SMTP port |
| `HISPLATFORM_SMTP_USERNAME` | `""` | SMTP username |
| `HISPLATFORM_SMTP_PASSWORD` | `""` | SMTP password; keep only in local environment/restricted credential files, never commit |
| `HISPLATFORM_SMTP_FROM` | `""` | Notification email sender address |
| `HISPLATFORM_SMTP_STARTTLS` | `true` | Whether SMTP uses STARTTLS |
| `HISPLATFORM_NOTIFICATION_TIMEOUT_SECONDS` | `8` | Notification webhook/SMTP request timeout in seconds |
| `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS` | `""` | Comma-separated host/IP/CIDR allowlist for notification webhooks targeting loopback/private/link-local/reserved addresses; denied by default (SSRF guard, redirects disabled) |
| `HISPLATFORM_BACKUP_BASE` | `var/backups` | Backup base directory (used by scripts and systemd backup unit) |
| `HISPLATFORM_BACKUP_KEEP` | `0` | Default backup retention count; `--keep` wins, `0` disables cleanup (installer default 7) |
| `HISPLATFORM_LOGIN_MAX_FAILURES` | `5` | Maximum login failures per window; 0 disables limiting |
| `HISPLATFORM_LOGIN_FAILURE_WINDOW_MINUTES` | `15` | Sliding login-failure window in minutes |
| `HISPLATFORM_LOGIN_LOCKOUT_MINUTES` | `15` | Lockout duration after exceeding the limit, in minutes |
| `HISPLATFORM_LOGIN_USERNAME_MAX_FAILURES` | `5` | Global per-username failure threshold across IPs; <=0 disables |
| `HISPLATFORM_LOGIN_IP_MAX_FAILURES` | `20` | Global per-IP failure threshold across usernames (anti password spraying); <=0 disables |
| `HISPLATFORM_LAST_SEEN_UPDATE_SECONDS` | `300` | Throttle interval for `last_seen_at` session writes, in seconds |
| `HISPLATFORM_DISK_WARN_PERCENT` | `85` | Disk usage warning threshold (percent) |
| `HISPLATFORM_DISK_CRITICAL_PERCENT` | `95` | Disk usage critical threshold (percent) |
| `HISPLATFORM_AUDIT_RETENTION_DAYS` | `90` | Audit-event retention in days |
| `HISPLATFORM_LOG_RETENTION_DAYS` | `14` | Retention for old `var/logs` files and terminal-run work dirs, in days |
| `HISPLATFORM_TEMP_RETENTION_HOURS` | `24` | Retention for `data/tmp` temporary files, in hours |
| `HISPLATFORM_API_HOST` | `127.0.0.1` | API bind address |
| `HISPLATFORM_API_PORT` | `8010` | API port in the example `.env` |

`config.py`, `scripts/start.sh` and deployment templates all default to port 8010 (`.env` can override). Disk watermarks, login limits, retention thresholds, security headers, trusted proxies, observability, API rate limits, quotas, notification allowlists and backup base/keep can all be overridden in `.env` and take effect after an API restart (`systemctl restart hisplatform.service` under systemd). Login/API rate-limit, alert throttle, quota-lock and LLM budget-reservation state live in API process memory and reset on restart. Provide `HISPLATFORM_AGENT_SECRET_KEY` as a random long string via environment/restricted EnvironmentFile/`.env` (read via Settings, process env wins) and do not commit it; when unset, `var/agent-llm.key` (mode 600) is generated automatically — keep either one separate from database backups. OIDC binds existing accounts by email only when the ID Token has `email_verified=true`, no longer auto-binds by username, and never stores unverified emails. The same applies to `HISPLATFORM_STORAGE_ENCRYPTION_KEY` or auto-generated `var/storage-encryption.key` (mode 600): back it up separately because losing it makes encrypted objects unrecoverable; backup output is decrypted plaintext unless the backup volume/disk is itself encrypted. Provide `HISPLATFORM_OIDC_CLIENT_SECRET` and `HISPLATFORM_SMTP_PASSWORD` only through local environment/restricted files as well. With `HISPLATFORM_EMBEDDED_SCHEDULER=false`, the API no longer starts the embedded scheduler/agent tasks/retention/alerts; an independent Worker process runs them (`var/worker.lock` enforces a single instance per host). Multi-node, PostgreSQL and load-balanced deployments require staging verification; see [docs/scaling.md](docs/scaling.md).

## UI pages

| Page | Path | Main functions |
| --- | --- | --- |
| Login | `/login` | Password login (with MFA challenge); shows an SSO button when OIDC is configured |
| Dashboard | `/` | Dataset/model/run counts, storage and GPU status, disk usage status and alert bar, recent/running/best runs, contribution heatmap switchable by user, current queue with click-switch between scheduler queue and tmux sessions plus owning users |
| Datasets | `/datasets` | Search, ingest from source, upload files or ZIP/TAR archives (auto-extracted), previews; cards show the dataset publish time; admins can delete a dataset from its detail page |
| Dataset detail | `/datasets/:id` | Multi-version selector, shape/bands/classes, publish time, RGB/GT preview, source paper, files, split creation/deletion with ratio/fixed-count validation, split map PNG, pixel spectral curve (click a pixel to view its spectrum), class names with edit dialog (name/description/notes/default patch/class names), split preset select/save/delete, "Train with this version"; editors can use "AI diagnose" (personal API) for quality issues, risks and suggested steps |
| Models | `/models` | Group by family; code variants per base model; cards show journal and year; filter by keyword, journal, and publication year; sync registry; model-package import (admin-only, 409 no-overwrite) and doctor (admin-only) with result dialog; admins can delete a model (hidden from the library, history kept) |
| Model detail | `/models/:id` | Source, entry, Python, adapter, capabilities, run history, model paper (title/authors/venue/DOI, local PDF when available), doctor result dialog; editors can use "AI diagnose" for readiness, issues and a test plan |
| Model assets | `/model-assets` | Grouped by base model; filter by base model, dataset, date and keyword; expand code variants and assets (dataset/seed/parameters), view details, edit name/notes, download checkpoints, return to run; admins can delete assets |
| Paper library | `/papers` | Upload a single PDF or a ZIP/TAR archive with automatic metadata and CAS partition detection; the platform deduplicates by file SHA-256, text fingerprint, DOI and title and offers a duplicate report; import existing files from `data/literature/`; filter by journal, year, partition, tags, reading status and favorites; keywords are extracted automatically, shown on cards/details, and clicking a card keyword fills the search box; search title, authors, venue, keywords, abstract, notes and PDF full text with fuzzy matching; 18 papers per page; favorite, edit or delete from each card |
| Agent | `/agent` | Supports `?tab=` deep links; segments: "Platform agent" (default; per-user sessions/messages, sensitive-path denial, read-only CLI by default / task-kind-controlled writes, personal API billing); "External agent" (personal token, MCP HTTP/stdio config, personal OpenAI-compatible gateway status/env and boundaries); "Orca agent" (admin-only) embeds Orca's own complete web client (Claude / Codex / OpenCode, terminals, worktrees, plugins; runtime detection, repository registration and pairing link; administrator-maintained shared runtime with accounts/billing separate from the platform); "Personal API & billing" configures provider/base URL/model/API key/reference prices/currency/monthly budget, tests the connection, shows personal monthly cost and call details, and admins see the all-user billing table; controlled paper-enrichment, dataset-bridge and model-diagnosis APIs remain available |
| Knowledge | `/knowledge` | Live paper–author–venue–tag–keyword–year–partition graph; Obsidian-style force canvas with draggable nodes, neighbour following, pan/zoom and label avoidance; node-type filters, node details, searchable/paginated entity index; re-checks every 15 seconds; export an Obsidian-compatible Markdown vault |
| Paper detail | `/papers/:id` | Embedded PDF reader; switch reading status, favorite, edit metadata, edit/save reading notes; editors can use "AI proofread/complete" to fill only blank fields and suggest tags (never overwrites existing fields/status/title/notes); open the source, download the PDF, or delete |
| Runs | `/runs` | Model-first filters by dataset/date/status; search covers name, model, dataset and notes; a collapsible form supports multiple parameter conditions (AND); clickable headers sort ascending/descending, and created time is shown with full date and seconds; model/dataset and notes are separate columns, with a multi-select column picker remembered locally; admins can multi-select and batch delete, with a 5-second confirmation countdown; supports experiment bundle zip import |
| New run | `/runs/new` | Model-family filter and model first, then one or more compatible datasets (one experiment set per dataset), split (ratio/fixed-count validation), parameters (numeric drafts keep `0.0005`/decimals/cleared/negative with min/max/step validation), seed/repeats validation, device, notes; supports parameter sweeps (Cartesian product) |
| Run detail | `/runs/:id` | Metrics, resource cost (GPU memory/utilization, CPU/RAM peaks), curves, per-class accuracy, confusion matrix, classification-map viewer (zoom/pan/overlay) with GeoTIFF labels export, artifacts, logs, cancel/retry/delete, experiment bundle zip export, capability-gated inference button (native PyTorch/SVM, or external models with `inference.entry`); editors can use "AI analyze" for strengths, concerns, next experiments and parameter suggestions |
| Benchmark | `/benchmark` | Benchmark matrix and leaderboard (grouped by model + dataset version + split fingerprint + protocol); filter by metric/dataset/model family/date range (BoardUI DateRangePicker); CSV/Markdown/LaTeX export |
| Group detail | `/groups/:id` | Multi-seed mean/std/min/max and runs |
| Compare | `/compare`, `/compare/:id` | Supports `runs`/`groups` params, group selection/preview; compare runs/groups: metrics, curves, per-class heatmap, confusion matrices, maps, config diff; saved-comparison panel (view/delete/export JSON/CSV/Markdown, save current with name/notes); loading/error states and retry |
| My account | `/account` | Current user profile: display name and password (shows the shared password hint); MFA (enable/recovery codes), personal API tokens (create/revoke/expiry/scopes, with presets "SDK/CLI (read/write)", "External agent access (read/write + gateway)", "Read-only"), and run completion/failure notifications (webhook and email) |
| Users & permissions | `/users` | Admin only: account list, add users, roles/status, password reset (shows the shared password hint) |
| Audit logs | `/audit-logs` | Admin only: login/logout, page reads and write-operation audit trail with user/method/result/time filters |
| Settings | `/settings` | System info, storage, disk watermark status and alert bar, automatic task status/retry; dynamically renders all schema settings (including `off`), numeric settings keep string drafts and validate, save/retry have busy/error handling |

## Workflow (dataset → split → run → compare)

1. **Dataset**: upload files or archives, or ingest a local dataset directory. Raw datasets are copied into the project at `data/dataset/` (`HISPLATFORM_DATASET_SOURCE_ROOT`, gitignored); files are copied into object storage, and rebuildable materialized caches remain under `var/cache`. Check shape, class count, labeled pixels, previews, and warnings. GT/cube spatial-size mismatches are rejected at ingest/load; non-contiguous GT class IDs map automatically to contiguous internal labels (class names/confusion matrices/inference align).
2. **Split**: create a per-class fixed-count, per-class ratio, manual per-class train/val/test, reference-protocol, or predefined-mask split. In manual mode, leaving the test count blank assigns the class remainder to test. Without an independent validation set, the platform can reuse the training set as validation, but records `val_is_train=True` and does not select epochs on the test set. Dataset detail lets you switch versions, edit metadata/class names, and select/save/delete split presets; ratio and fixed-count inputs are validated.
3. **Run**: choose a model (optional family filter), then one or more compatible datasets; selecting several datasets creates one experiment set per dataset. Then choose the split; model architecture parameters stay in section 3, while training parameters and seed/repeats/device/notes are grouped in section 4 (Experiment settings); numeric inputs keep string drafts and validate min/max/step, and native params are also validated server-side (`test_every` remains accepted for compatibility but test is evaluated once on the final model); optionally enable a sweep (Cartesian product of parameters; optional `split_id`, backend auto-uses the default split and creates one RunGroup when omitted; API `POST /api/runs/sweep`). If no split is selected, the backend creates/reuses one: reference protocol for Botswana, KSC, PaviaU, and WHU-Hi-LongKou; 10% train / 10% validation stratified ratio for other datasets. The run is queued and executed by the scheduler in a dedicated tmux session; closing the browser or SSH does not interrupt it. Multi-seed runs are grouped automatically. The dashboard “Current queue” switches by click between the scheduler queue and all tmux sessions, showing the owning user. Per-user webhook/email notifications can be configured in account settings; run detail exports a bundle zip (with `environment.json` snapshot) and the runs page imports bundles (`GET /api/runs/{id}/bundle`, `POST /api/runs/import-bundle`).
4. **Inspect**: watch live logs and per-epoch metrics; after completion, inspect checkpoints, confusion matrix, classification map (zoom/pan/overlay and GeoTIFF labels export), and configuration. Cancel, retry, or delete as needed.
5. **Infer**: for models declaring inference capability, launch an inference run from a checkpoint (optional `split_id` in the request); it creates a new run linked by `parent_run_id`. With `split_id`, standard metrics are computed only on that split's test pixels (`evaluation_scope=test_split`, `split_fingerprint`, `test_samples`) and persisted; without it `evaluation_scope=full_scene`, full-scene metrics stay only in summary `full_scene_metrics` and do not enter standard test metrics/comparisons/benchmarks. Native PyTorch/SVM load preprocessing from the checkpoint; legacy checkpoints without transforms mark `legacy_refit`/`legacy_warning`; external models need an `inference.entry` in their adapter YAML (none of the 19 current adapters sets it yet).
6. **Compare**: select completed runs or groups (`/compare?runs=...&groups=...`, group preview); review metrics, curves, per-class results, confusion matrices, maps, and config differences; save current comparison with a name/notes and manage saved comparisons in the saved-comparison panel (view/delete/export JSON/CSV/Markdown). Use the Benchmark page (`/benchmark`) for the benchmark matrix and leaderboard with CSV/Markdown/LaTeX export (`/api/benchmarks`, `/api/benchmarks/export`, `/api/benchmarks/leaderboard`); cells are grouped by model + dataset version + split fingerprint + protocol and imported runs are excluded.

### Personal API and AI workflow

1. Open sidebar "Agent → Personal API & billing", choose a provider (deepseek/openai/anthropic/google/moonshot/qwen/zhipu/custom), fill base URL, model, API key, currency, input/output reference prices (per million tokens) and monthly budget (0 unlimited), and save. The API key is stored encrypted; the UI only shows a `****abcd` mask, and saving with a blank key keeps the old one.
2. Click "Test connection" to send a minimal request with the saved config (operation=`config:test`); the result shows reply, latency, tokens and estimated cost, and is recorded in personal billing. Save the config first.
3. On paper detail click "AI proofread/complete", on dataset/model detail click "AI diagnose", on run detail click "AI analyze". The platform first creates an `AgentTask` (`llm_paper`/`llm_dataset`/`llm_model`/`llm_run`), calls the upstream model through the current user's personal API, and writes the usage/cost independently to `agent_usage_events`. The paper workflow only fills blank authors/venue/year/doi/abstract and adds up to 5 unique suggested tags without overwriting existing fields or changing status/title/notes/url; `POST /api/agent/workflows/paper/{id}?apply=false` previews suggestions only.
4. The result dialog shows summary, diagnosis/analysis items, suggested tags/notes, applied fields and this call's tokens/cost; failures map 400 (not configured/disabled/key decrypt failed)/402 (monthly budget exhausted)/404 (target missing)/502 (upstream error) to Chinese guidance.
5. "My billing" shows monthly requests, tokens, estimated cost, budget progress and call details; admins also see the "Admin billing overview" with per-user config, current-month cost/budget usage, all-time cost and last used time. Costs are estimates from configured reference prices; actual provider bills prevail.
6. Personal API applies to platform workflow actions, `/api/agent/llm/*`, platform-native agent chat, background automatic tasks when the creator configured a personal API, and the external-agent personal model gateway (OpenAI-compatible providers only); the Orca tab's embedded client still uses the shared Orca runtime on the server for chats/terminals, with independent runtime accounts and billing.

### Platform agent, account security, and SDK

1. Open sidebar "Agent → Platform agent" to create chat sessions. Sessions and messages are stored per user in the database; model calls use the current user's personal API and bill the personal ledger. The backend JSON-Action tool loop can list/read files (`var/` allows only `var/model_packages` and task work dirs, rejecting key/credential files), perform whitelisted writes to `adapters/`, `vendor/models/`, `var/model_packages/` and task directories, run a read-only CLI (overview/health; models list|analyze; datasets list|compatibility; papers missing|context), and finish with `finish`.
2. Background automatic tasks (paper enrichment, model-package adaptation, dataset bridge, dataset loader changes) use the creator's personal API when configured, otherwise fall back to ZCode; task queue claims atomically (queued->running), restart requeues running tasks with attempts<2 and marks exhausted ones failed; each task type allows only task-specific controlled CLI mutations (literature: papers enrich/apply; model_import/dataset_script: models doctor; dataset_bridge: datasets bridge); task retry is creator-or-admin only.
3. In "My account", enable MFA (TOTP with recovery codes), manage API tokens (`hsi_pat_...`, scopes `read`/`write`/`agent`, presets such as "External agent access" and "Read-only", expiry/revoke), and configure notifications (webhook and/or SMTP email, with separate success/failure toggles; API `/api/auth/notifications`).
4. For OIDC single sign-on, an administrator configures the OIDC environment variables and users sign in with the SSO button on the login page (PKCE, JWT verification, optional auto-create users, admin group mapping). Real external OIDC/SMTP flows must be verified in the target environment.
5. For script integration, create an API token in "My account" and use `HSIClient` or the `sdk/hsi_client.py` CLI (health, runs, datasets upload, benchmarks, bundle, etc.). `/api/v1/...` is a versioned alias for `/api/...` with an `X-API-Version: v1` response header. A token's plaintext is shown only once at creation; never commit it.

### External agent access

For agents installed on users' own machines (Orca, Claude Code, Codex, OpenCode, etc.), the server does not need to run a per-user agent runtime; full instructions, examples and troubleshooting are in [docs/external-agent.md](docs/external-agent.md).

1. Sign in with a dedicated multi-user account and configure a personal model API in "Agent → Personal API & billing" (use an OpenAI-compatible provider for the platform gateway; for Anthropic/Google, let the agent use its own provider account).
2. In "My account → API tokens", create a token with the "External agent access (read/write + gateway)" preset (`read,write,agent` scopes); plaintext is shown only once. Existing `read,write` tokens still work for normal API/SDK but cannot call MCP or the gateway.
3. Connect platform tools: Streamable HTTP agents configure `POST https://<platform-domain>/api/mcp` with header `Authorization: Bearer hsi_pat_...` (protocol 2024-11-05/2025-03-26/2025-06-18); stdio-only clients use the repository's zero-dependency bridge `python sdk/hsi_mcp.py` (`HISPLATFORM_BASE_URL`/`HISPLATFORM_TOKEN` env vars, or `--base-url`/`--token`/`--timeout`). MCP exposes 121 schema-generated semantic tools covering every domain (datasets/splits/visualization, models/assets, runs/inference/bundles, benchmarks/comparisons/groups, papers/knowledge/files, system/settings/users/audit, personal API/agents/Orca) plus `list_platform_api_endpoints` / `describe_platform_api_operation` / `platform_api_request` universal tools that discover and call any `/api/**` REST operation (JSON/query/Base64 multipart uploads); calls run as the token owner, viewers can use only read tools, admin endpoints enforce the admin role, writes obey quota/rate-limit rules, and all calls are audited.
4. Optional model gateway: point an OpenAI-compatible agent's Base URL to `https://<platform-domain>/api/agent/gateway/v1`, set the API key to the personal token (`hsi_pat_...`, not the upstream key), and set the model to the one configured in the personal profile; `GET /models` and `POST /chat/completions` proxy to the user's stored personal model API, support `tools`/`tool_choice` and SSE streaming, and record success/failure calls in `agent_usage_events` under the monthly budget (402 when exceeded).
5. The "Agent → External agent" segment shows token requirements, MCP HTTP/stdio snippets, gateway status and env vars, and links to account settings or personal API configuration; `GET /api/agent/external/config` (editor only) returns connection details without secrets. The embedded "Orca agent" tab remains an administrator-maintained shared runtime (admin-only; non-admin APIs/proxy/WS get 403/1008) independent of the personal ledger; MCP Orca tools and model-package import/doctor are admin-only, and `retry_agent_task` is creator-or-admin.

## Model integration status

### Native models (implemented)

| Slug | Name | Family | Input | Backend | Status |
| --- | --- | --- | --- | --- | --- |
| `svm` | SVM (RBF) | Classical | spectra | scikit-learn | ready (training and joblib inference) |
| `mlp` | MLP | Classical | spectra | PyTorch | ready |
| `cnn1d` | 1D-CNN | CNN | spectra | PyTorch | ready |
| `cnn2d` | 2D-CNN | CNN | patch (default PCA 30) | PyTorch | ready |
| `cnn3d` | 3D-CNN | CNN | patch3d (default PCA 30) | PyTorch | ready |
| `hybridsn` | HybridSN | CNN | patch3d (default PCA 30) | PyTorch | ready |

Native models are synchronized into the `models` table at startup by `sync_native_models()`. Defaults and parameter schemas come from `training/native_models.py`; shared training parameters come from `services/model_registry.py`. All native models write `capabilities.inference=true`; SVM uses joblib, and new checkpoints store preprocessing metadata while remaining compatible with legacy bare SVC checkpoints.

### External models (19 adapters)

> See [docs/model-matrix.md](docs/model-matrix.md) for the per-model readiness matrix.

- The framework is in `services/adapters.py` (YAML loading, parameter validation, command building, result parsing, artifact collection) and `services/runner_external.py` (subprocess execution).
- All external models default to the `Mamba_test` interpreter; GCN uses the TensorFlow 1.x-compatible venv `$HOME/lab/.venvs/compare_tf`.
- Repositories differ in data root, output layout, result format, and checkpoint semantics; the adapter catalog records capabilities instead of inventing missing artifacts.
- The model library's “source / reproduction” tag comes from `code_availability`: `source` means the paper or authors published official code, `reproduction` means no official code was published and the implementation follows the paper. Native models declare it in `training/native_models.py`; external models declare it in their adapter YAML.
- External models use their own Python environment; the platform does not install their dependencies into `hsi-platform`.
- External inference/checkpoint semantics are not unified. Native PyTorch/SVM checkpoints are supported directly, while external models have an optional `inference:` extension point (entry, checkpoint flag, overridable CLI flags, label-map/classification-map globs). All 19 current adapters leave `inference:` unconfigured with `capabilities.inference: false`, so external inference is not yet available; configure `inference.entry` per model and verify on real models.

## Model assets and container runtime

### Model assets

- Each completed training run creates one `model_assets` row bound to the best checkpoint (nullable for models without weights).
- Asset names are editable; run, checkpoint, metrics and split fingerprint stay unchanged. One run has at most one asset.
- A run with an asset cannot be deleted until the asset is deleted. Deleting an asset does not delete the run or checkpoint file.
- UI: `/model-assets`, grouped by base model, filterable by base model, dataset, date and keyword, with expandable code variants and experiment records (dataset/seed/parameters), asset detail dialog and name/notes editing; API: `GET /api/model-assets/groups`, `GET/PATCH/DELETE /api/model-assets` with `model_id`, `base_model`, `dataset_id`, `date_from`, `date_to`, and `q` filters; historical records keep `stage` for API queries.

### Containerized external models

```bash
./scripts/build_model_image.sh
# then set in .env (docker is already the default):
HISPLATFORM_MODEL_RUNTIME=docker
HISPLATFORM_DOCKER_IMAGE=hsi-model-runner:cu118
HISPLATFORM_DOCKER_PYTHON=/opt/env/bin/python
./scripts/start.sh
```

The platform defaults to the `HISPLATFORM_MODEL_RUNTIME=docker` sandbox (host runtime remains available as a trusted fallback). The image uses the locally available `ubuntu:24.04` base plus a conda-pack of `Mamba_test`; CUDA user-space libraries come from the conda env and the NVIDIA runtime injects the driver. It is built and verified locally (15.9GB, CUDA available). Runs use `docker run --rm --network=none --ipc=private --cap-drop=ALL --security-opt=no-new-privileges --read-only --tmpfs /tmp:rw,nosuid,nodev,size=2g --pids-limit 512` (plus `--gpus all` for CUDA and a non-root user), mounting only model source read-only, data read-only, sandbox links read-only and the run work directory read-write; no repo-wide mount or `--ipc=host`, dangerous `docker_extra_args` overrides are filtered, and source repositories stay untouched. The local user is now in the docker group; scripts auto re-exec via `sg docker` when the current shell has stale groups. GCN stays on the host TF venv; its GPU path is limited by TensorFlow/CUDA compatibility and defaults to CPU.

### Historical result import

Existing experiment outputs can be imported without touching the source directories:

```bash
# scan only; prints per-model/dataset counts and estimated artifact size
python scripts/import_history.py --dry-run

# write runs and copy result files into MinIO; use --limit for a small batch
python scripts/import_history.py --apply --limit 20
python scripts/import_history.py --apply
```

- Default roots: `../lab/Mamba_test`, `../lab/对比模型`, `../lab/对比结果`.
- Handles `summary.json` and `metrics.json`; resolves model, dataset, seed, OA/AA/Kappa, per-class metrics and confusion matrices.
- Skips backup, legacy, smoke, probe, debug, worktree, scratch and demo directories by default.
- Copies result files, logs, maps, confusion matrices and checkpoints into `runs/<id>/...`; training runs with checkpoints get model assets.
- Idempotent: a `[history:<key>]` marker derived from the file path and content prevents duplicate imports.
- Imported runs use the `imported` tag and work in comparisons.

## Users and permissions

- **First visit**: when the `users` table is empty, the UI shows “create administrator”; creating the account logs in automatically.
- **Roles**:
  - `admin`: user management, model sync, model-package import/doctor, shared Orca, all create/update/delete actions;
  - `researcher`: datasets, runs, comparisons, etc., but no user management, model-package import/doctor, or shared Orca;
  - `viewer`: read-only across datasets, runs, comparisons, models and literature.
- **Login, MFA, and OIDC**: `POST /api/auth/login` sets an HttpOnly session cookie (7 days by default); accounts with MFA enabled go through a TOTP/recovery-code challenge. Failed logins use three in-memory sliding-window buckets (client IP + lowercase username, global username, global IP): defaults are 5 failures per (IP, username), 5 per username globally, and 20 per IP globally in 15 minutes (`HISPLATFORM_LOGIN_MAX_FAILURES` / `HISPLATFORM_LOGIN_USERNAME_MAX_FAILURES` / `HISPLATFORM_LOGIN_IP_MAX_FAILURES`), with a 15-minute lockout; blocked attempts return 429 with `Retry-After`, and a successful login clears the (IP, username) and username counters (the IP bucket is kept to prevent resetting spraying counters with a self-owned account). With OIDC configured, the login page shows an SSO button using the PKCE authorization-code flow with JWT verification, optional auto-create users (`HISPLATFORM_OIDC_AUTO_CREATE_USERS`, `HISPLATFORM_OIDC_DEFAULT_ROLE`) and admin group mapping (`HISPLATFORM_OIDC_ADMIN_GROUP`); email-based binding requires `email_verified=true`, username auto-binding is removed, unverified emails are not stored, and existing subjects are reused. Password changes, MFA enable/disable, and admin password resets revoke the user's other sessions while keeping the current one.
- **Account security and API tokens**: account settings can enable/disable TOTP MFA and view recovery codes, create/revoke personal API tokens (`hsi_pat_...`; scopes limited to `read`/`write`/`agent` and validated/canonicalized, default `read,write`; presets "External agent access" `read,write,agent` and "Read-only" `read`; expiry, plaintext shown once at creation, only digest/prefix stored; `Authorization: Bearer` accesses protected APIs, `require_user` requires `read` for GET/HEAD/OPTIONS and `write` for other methods with `/api/mcp` handling tool-level scopes, viewer tokens stay read-only; MCP and the model gateway also require the `agent` scope and a real account ID), and configure run completion/failure notifications (webhook and SMTP email, `/api/auth/notifications`).
- **Password hint**: `/api/auth/status` returns `password_hint` (at least 8 characters, 12+ recommended with mixed case, digits and symbols); login, administrator setup, account, and user-management pages display it.
- **Session activity**: `user_sessions.last_seen_at` is updated on requests but throttled by `HISPLATFORM_LAST_SEEN_UPDATE_SECONDS` (default 300 seconds) to avoid high-frequency SQLite writes.
- **User management**: admins open the dedicated “Users & permissions” page from the bottom-left team menu to add users, change roles, deactivate accounts and reset passwords; it is not a separate sidebar nav item. Clicking the avatar opens “My account” directly.
- **Audit logs**: admins open the “Audit logs” page from the team menu. Login, logout, page-data reads (GET) and every write request (POST/PUT/PATCH/DELETE) record the user, role, path, result, IP, duration and timestamp. Repeated GETs for the same user/path/query within 5 minutes are merged to avoid polling noise; filterable by user, method, result and date.
- **Shared lab data**: datasets and models are shared by authenticated users; runs show their creator. Every write is checked on the backend, not only hidden in the UI.
- **API**: `/api/auth/*` and `/api/users` handle authentication; all other `/api/*` routes require a session or Bearer token (`POST /api/mcp` and `/api/agent/gateway/v1/*` also require the `agent` scope; gateway and external config are editor-only; model-package import/doctor and shared Orca APIs/proxy are admin-only; `retry_agent_task` is creator-or-admin), while `/api/v1/...` transparently aliases `/api/...` and returns `X-API-Version: v1`; `/api/health`, `/api/health/live`, `/api/health/ready`, `/livez`, `/readyz`, `/api/health/detailed`, `/metrics` (per rules) and `POST /api/client-errors` stay public. `/api/system` exposes a `security` section with configuration warnings.
- **Quotas**: `GET /api/auth/quota` returns the current user's storage usage/quota/remaining and dataset/run/paper breakdown; admins may pass `user_id`. Exceeding storage quota returns 413, exceeding per-user active run concurrency returns 429.
- **Personal API and billing**: each editor (admin/researcher) can configure a personal model API under "Agent → Personal API & billing"; viewers cannot configure or call it, and admins see the all-user billing overview. API keys are Fernet-encrypted in `user_llm_configs`, with the key from `HISPLATFORM_AGENT_SECRET_KEY` (read via Settings from process env/`.env`, env wins) or `var/agent-llm.key` (mode 600); APIs only return the `****abcd` mask. Every call (success or failure) is written to `agent_usage_events`, monthly budget is tracked by UTC calendar month, budget check+reservation is atomic under an in-process lock shared with the gateway and reservations are released in `finally`, and exceeding the budget returns 402. Personal API is used by platform workflows, `/api/agent/llm/*`, platform-native agent chat, background automatic tasks when configured, and the external-agent personal model gateway (OpenAI-compatible providers only); embedded Orca chats use its separate runtime accounts and billing.
- **Platform-native agent**: the default segment on `/agent`; sessions/messages are stored per user; the tool loop permits only file listing/reading (`var/` limited to `var/model_packages` and task dirs), whitelisted directory writes and a restricted whitelisted CLI (read-only by default, task-kind-controlled writes for background tasks); untrusted model output remains constrained by backend allowlists. Background automatic tasks prefer the creator's personal API and fall back to ZCode when absent (sanitized env); the task queue atomically claims queued->running, requeues running tasks with attempts<2 on restart and marks exhausted tasks failed; `retry_agent_task` is creator-or-admin.
- **External agent**: user-installed agents act through a personal API token (`agent` scope required; viewers may call read MCP tools while writes obey role rules; model gateway and external config are editor-only); `POST /api/mcp` skips the outer editor-write middleware and instead reuses role/quota/rate-limit/audit when forwarding tools to existing REST APIs; model-package import/doctor and Orca tools are admin-only, shared Orca APIs/proxy/tabs are admin-only; `GET /api/agent/external/config` is editor-only and returns connection details without secrets.
- Passwords use salted PBKDF2-SHA256 hashes; users and sessions live in `users` / `user_sessions`; no plaintext password is stored in configuration.

## Project boundaries and read-only sources

- **Original data is read-only**: external datasets, model repositories, and historical result directories are only read during copy/import; the running platform uses `data/dataset` and `vendor/models/compare`, and never writes back to the originals.
- **Model source copies**: the 19 external model repositories are copied to `vendor/models/compare/`; adapters and containers use the copies. Future model changes go into the copies only.
- **Results stay in the project**: SQLite at `var/hsi.db`, MinIO objects at `var/minio-data/`, local objects at `var/objects/`, run work directories at `var/work/`, caches and logs at `var/cache/` and `var/logs/`, model packages extracted under `var/model_packages/`, the personal API encryption key at `var/agent-llm.key` and object-storage encryption key at `var/storage-encryption.key` (both mode 600), and the independent-worker lock at `var/worker.lock`. All are project-local and gitignored; back up key files separately.
- **Historical results are copied, not referenced**: metrics go into the project database, while result files, logs, maps and checkpoints are copied into the project MinIO; source result directories stay untouched.
- **The container is environment-only**: `hsi-model-runner:cu118` provides Python/CUDA dependencies; it neither contains nor modifies the original model repositories.

## Database and object storage

### Database

- SQLite at `var/hsi.db`; WAL mode and foreign keys enabled.
- 47 ORM business tables normalized to 3NF: files; datasets/versions/classes/files; splits/params/class stats/presets; models/params/defaults/capabilities/attributes; run groups/runs/params/tags/summaries/metrics/per-class metrics/confusion/artifacts/checkpoints/resources; papers/tags/content; users/sessions; comparisons/links/options; audit events; agent adaptation tasks, platform settings; personal LLM configs (`user_llm_configs`); LLM usage ledger (`agent_usage_events`); personal-agent chat sessions/messages (`agent_chat_sessions`, `agent_chat_messages`); personal API tokens (`api_tokens`). MFA/OIDC fields and notification settings live on `users` (`oidc_subject`, `mfa_enabled`, `mfa_secret_encrypted`, `mfa_recovery_codes`, `notify_webhook_url`, `notify_email`, `notify_on_success`, `notify_on_failure`).
- Arrays and binaries are not stored in the database; the DB stores object keys, SHA-256, sizes, parameters, and metrics.
- Migrations: `alembic.ini` + `migrations/` (`0001`–`0005`: `0001` baseline creates 42 ORM business tables, `0002_agent_llm` adds `user_llm_configs` and `agent_usage_events`, `0003_personal_agent` adds personal-agent chat sessions/messages, `0004_auth_mfa_oidc` adds MFA/OIDC columns, `0005_api_tokens_notifications` adds `api_tokens` and notification fields, 47 ORM business tables total; current local database has `alembic_version=0005` with 48 SQLite tables including `alembic_version`). `init_db()` runs `upgrade head` on an empty database, repairs historical columns and stamps+upgrades a legacy database without `alembic_version`, and upgrades versioned databases. Legacy tables outside the ORM (such as the empty `agent_sessions` and `agent_messages` tables) or unreferenced/missing FileRecords and orphan objects are not removed automatically; `scripts/check_consistency.py` reports them, and `--fix` only deletes unreferenced FileRecords whose objects are missing, leaving legacy tables and orphan objects for manual review.
- `user_llm_configs` has one row per user (`user_id` UNIQUE) storing provider/base_url/model/api_key_encrypted/api_key_last4/prices/currency/monthly_budget/enabled; `agent_usage_events` stores per-call provider/model/operation/tokens/cost/currency/price snapshot/status/error/request_id/meta/created_at with a `(user_id, created_at)` index (external gateway writes `gateway.chat`/`gateway.chat.stream`); `agent_chat_sessions`/`agent_chat_messages` store per-user platform-agent sessions and messages; `api_tokens` stores token name, digest, prefix, scopes (`read`/`write`/`agent`), expiry, revocation and last-used information (the `scopes` column already existed; external agent support added no migration or table).
- See [docs/architecture.md](docs/architecture.md#5-数据库-3nf-设计) for the full table list and relationships.

### Object storage

Default bucket: `hsi-platform`. Main keys:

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

With the local backend, the root is `var/objects/` and the key layout is identical. The object-store interface provides `list_keys()` and `object_size()` for backup scripts and consistency inspection; see [docs/backup-restore.md](docs/backup-restore.md) for backup/restore and inspection commands. See [docs/architecture.md](docs/architecture.md#6-对象存储布局) for cache/work/log paths.

### Object-storage encryption at rest

Object-store writes are encrypted by default with the AES-256-GCM chunked streaming format `HISENC1`, transparent to the object store: metadata and object keys are unchanged, reads decrypt automatically, and plaintext objects written before the upgrade remain readable. The switch is `HISPLATFORM_STORAGE_ENCRYPTION_ENABLED=true` (default), and the key comes from `HISPLATFORM_STORAGE_ENCRYPTION_KEY` or an auto-generated `var/storage-encryption.key` (mode 600). **Losing the key means encrypted objects cannot be recovered**, so back it up separately from database/object backups; backup output is decrypted plaintext unless the backup volume/disk itself is encrypted; database-file encryption at rest remains the responsibility of OS/infrastructure disk encryption.

## Adding an external adapter

External adapters are YAML files (`*.yml` or `*.yaml`) under `adapters/`. They are loaded at startup or by `POST /api/models/sync`. Minimal example (placeholders; adjust to the real repository):

```yaml
slug: example-net
name: ExampleNet
family: External
description: Example external HSI classifier adapter
code_availability: reproduction         # source = official code published; reproduction = paper-based implementation
source_path: vendor/models/compare/ExampleNet   # in-repo source copy; refresh with scripts/vendor_model_code.py
entry: train.py
python_env: your-external-env           # resolves to ~/miniconda3/envs/<env>/bin/python; alternatively use python: /path/to/python
supported_datasets: ["*"]               # or ["PaviaU", "KSC"]
dataset_flag: --dataset
data_root_flag: --data-root             # use when the external repo requires an explicit data root
seed_flag: --seed
split_seed_flag: --split-seed           # optional: separate split seed control
split_seed_value: 42
device_flag: --device
device_mode: cuda_index                 # or name
output_flag: --output-dir
output_subdir: outputs
cwd_mode: sandbox                       # sandbox or repo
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
# Optional: external inference entry; capabilities.inference becomes true only
# when entry is configured. None of the 19 current adapters configures this block.
# inference:
#   entry: infer.py
#   checkpoint_flag: --checkpoint         # default: --checkpoint
#   labels_glob: "**/classification_labels.npy"
#   map_glob: "**/classification_map.png"
```

Steps:

1. Create the YAML with `slug`, `name`, `source_path`, `entry`; use `python_env` for an external conda environment or `python` for an interpreter path.
2. Declare parameters in `param_schema`; add `cli` for parameters that map to command-line flags. Supported types: `int`, `float`, `bool`, `str`, `select`.
3. Describe CLI conventions with `dataset_flag`, `data_root_flag`, `seed_flag`, `split_seed_flag`, `extra_seed_args`, `device_flag`, `output_flag`, and `run_id_flag`. `device_mode=cuda_index` passes a GPU index; `name` passes `cuda`/`cpu`; `split_seed_value` controls the split seed.
4. Describe the result JSON with `result.glob` and `result.metrics`; `scale=100` means percentages, `scale=1` means 0–1.
5. Collect artifacts with `artifacts[].glob`; `kind=checkpoint` also creates `checkpoints` rows.
6. Click "Sync models" in the UI, then have an admin run the model doctor (result dialog shows checks). Inspect `models.status` and `status_detail`; doctor is admin-only, accepts only dotted module identifiers and runs in an isolated subprocess.
7. Select the model in a new run and ensure `supported_datasets` matches.
8. Validate the command, log parsing, result JSON, and artifact upload on a small dataset/short run before scaling up.
9. To support external inference, add a top-level `inference:` block and at least set `entry` (relative to `source_path`). You may override `checkpoint_flag` (default `--checkpoint`), `dataset_flag`, `data_root_flag`, `seed_flag`, `device_flag`, `device_mode`, `output_flag`, `run_id_flag`, `output_subdir`, `fixed_args`, `labels_glob` (default `**/classification_labels.npy`), and `map_glob`. The entry must write a 2-D integer label map (0 = background, 1..C = classes) or a classification-map PNG; the platform validates the shape, computes metrics against the dataset GT mapped by sorted class IDs, and uploads artifacts; the inference request accepts an optional `split_id` (without it only summary `full_scene_metrics` reference is kept). Sync models and verify on the real model after configuring it.

Caveats:

- Some external repositories write to hard-coded output directories. `runner_external.py` searches the requested output directory first and falls back to the repository, but the adapter should still set `output_flag` correctly.
- External logs need parseable epoch lines (for example `epoch 1 loss=... OA=...`) for per-epoch metrics; otherwise only the final result is recorded.
- Python interpreter paths are environment-specific. Do not commit machine-specific absolute paths to a public repository.
- External inference is currently only an extension point: all 19 adapters leave `inference:` unconfigured and `capabilities.inference` is false, so creating an external inference run is rejected; do not assume every external model supports inference.
- All 19 adapters have PaviaU one-epoch smoke records, but repositories differ in data layout, outputs, and logs; `doctor` passing, a model showing `ready`, or a single smoke run does not prove a given scenario works. Validate a full training run on a small dataset/short run first, and configure/verify `inference:` individually when inference is needed.

## Testing and verification

Backend pytest has **262** tests across 37 files (new `tests/test_security_ops_hardening.py` with 16 cases: model import/doctor admin+isolation, Docker sandbox/arg filtering, personal-agent sensitive paths/CLI, ZCode/Orca env sanitization, Orca admin-only, task retry permissions, webhook SSRF, file response safety, LLM budget atomic reserve/release, agent secret key Settings, password/MFA session revocation, health probes, import-bundle rate-limit bucket, systemd permissions/release gate; plus `tests/test_personal_agent.py` task-kind controlled CLI and restart requeue/attempt-cap tests; updated training/dataset/benchmark/SVM/external-inference/backup/OIDC/audit tests; all pass when run file-by-file, full single-process summary was interrupted by external SIGKILL and is not treated as a stable pass). Coverage also includes the unified 5 GB upload limit, paper-archive count limit, ingestion (ZIP/TAR uploads, nested extraction, GT-size rejection, non-contiguous class mapping, cache manifest/sha256 validation), split fingerprints, native training (train-only preprocessing, final-only test, AA, safe checkpoint loading), API behavior, external adapters, Docker sandbox construction/arg filtering, model-package import/doctor permission isolation, the paper library (archives, deduplication, partition/keyword filters, full-text and fuzzy search), the knowledge graph/Obsidian export, auth security (TOTP MFA, OIDC verified-email/no-username-binding, API tokens/scopes, session revocation, webhook SSRF, safe file responses), inspection, migrations (0001–0005), retention, SVM/external inference (`split_id` scope, legacy markers, joblib trust checks), OpenAPI contract, personal API encryption/config/billing/atomic budget/workflows, platform-native agent/tool allowlist/env sanitization/task queue restart recovery, external agent config/model gateway/MCP full tool catalog/discovery/generic REST/stdio bridge, benchmark grouping by version/split/protocol, parameter sweeps, experiment bundles, visualization APIs, notifications, storage encryption, Worker lock/independent Worker, SDK/CLI, security headers/trusted proxies/request ID/JSON logs/metrics/alert webhook/client error reporting, general rate limiting, storage/concurrency quotas, backup cross-check/restore protection, systemd permissions and release gate. The frontend has **15 vitest files with 172 tests** (new `lib/compare.test.ts`, `lib/params.test.ts`), passing `npm run test:coverage` (statements/branches/functions/lines 94.86/88.42/98.03/95.83); lint 0 errors/0 warnings and build pass; UI smoke 22 pages/scenarios pass. **Note**: real systemd/nginx installation, external OIDC/SMTP live flows, and end-to-end flows with a real user-installed agent were not executed in this environment; they are covered by mock/unit tests only.

GitHub Actions CI (`.github/workflows/ci.yml`) runs on push/PR:
- `backend`: Python 3.10 + CPU torch, `pytest --cov=hsi_platform --cov-report=term-missing --cov-fail-under=55` plus OpenAPI snapshot check;
- `frontend`: Node 22.12.0 + `npm ci` + lint + test + coverage + build (vitest coverage thresholds);
- `e2e`: builds the frontend, starts a temporary isolated backend on port 8031 (`HISPLATFORM_ROOT_DIR` temp dir + `HISPLATFORM_AUTH_DISABLED=1` + local storage), runs Playwright `ui-smoke` (22 pages/scenarios including `/benchmark` and `/agent`), and uploads the `var/ui-smoke` artifact.
- `.github/workflows/security.yml`: CodeQL (python + javascript-typescript) and PR Dependency Review (fail on high); `.github/workflows/release.yml`: `v*` tags first run a test/security gate job (OpenAPI snapshot check + pytest), then build Python dist + `frontend-dist.tar.gz` and run `gh release create/upload`; `.github/dependabot.yml`: weekly pip/npm/github-actions and monthly docker updates; `.github/constraints.txt` pins key FastAPI/Pydantic/SQLAlchemy/Alembic/cryptography versions.

Existing verification:

- Synthetic dataset → split → native MLP training → metrics/checkpoints/classification map → inference.
- SVM joblib checkpoint inference end to end (`tests/test_svm_inference.py`).
- API endpoint responses (`/api/health`, `/api/health/live`, `/api/health/ready`, `/api/health/detailed`, `/metrics`, dataset/model/run/comparison/agent endpoints).
- Frontend build: `cd frontend && npm run build` (`tsc -b` + Vite).
- Frontend tests, coverage, and lint: `cd frontend && npm test` (15 files, 172 tests), `npm run test:coverage` (v8 coverage thresholds passing, statements/branches/functions/lines 94.86/88.42/98.03/95.83), `npm run lint` (0/0).
- OpenAPI contract snapshot: `docs/openapi.json` (**118 paths**, **193295 bytes**; `InferenceRequest.split_id` and benchmark filter params added, health readiness probes `include_in_schema=False`), checked against the current FastAPI schema with `python scripts/export_openapi.py --check`.
- Playwright UI smoke: `cd frontend && npm run ui-smoke`, checking 22 pages/scenarios (including `/benchmark` and `/agent`) all pass, covering model/dataset details, comparison results, import modal, mobile navigation, and horizontal overflow; screenshots and the report go to `var/ui-smoke/`; the CI E2E job runs this smoke automatically.
- DB/ORM and migration consistency: `models.py` defines 47 ORM business tables matching `Base.metadata`; Alembic migrations `0001`–`0005` match them, and `tests/test_migrations.py` covers upgrade/downgrade and legacy stamping.
- Deployment/observability verification: current local database has `alembic_version=0005`, 48 SQLite tables (47 ORM business tables + `alembic_version`); `/api/health`, `/api/health/live`, `/api/health/ready`, `/livez`, `/readyz`, `/api/health/detailed`, and `/metrics` were verified after startup (readiness returns 503 on DB/object-store failures without leaking internals; a disk warning still returns detailed health with `status`).
- Consistency inspection: `python scripts/check_consistency.py` checks missing objects, orphan objects, unreferenced FileRecords, and unmanaged tables. A legacy local database may report `agent_sessions`/`agent_messages` (empty tables), unreferenced FileRecords with missing objects, and orphan objects; `--fix` only removes the unreferenced FileRecords.
- External agent access: `tests/test_external_agent.py` covers token scope validation/enforcement, external config permissions, the OpenAI-compatible gateway (non-stream/stream, tool passthrough, budget reservation/402, ledger records, non-OpenAI provider rejection), the MCP protocol (initialize/ping/tools/list/tools/call/notifications/batch, tool dispatch, viewer read-only limits, error mapping) and the stdio bridge; frontend `external-agent.test.ts` covers config snippet generation and scope parsing.
- Test isolation: `tests/conftest.py` uses `HISPLATFORM_ROOT_DIR` (with legacy `HISPLATFORM_ROOT` compatibility) to isolate test databases, objects, caches, logs, and temp directories, so tests never write the real `data/tmp`.
- Security/correctness hardening tests: `tests/test_security_ops_hardening.py` plus updated training/dataset/benchmark/backup/OIDC/audit/personal-agent tests cover non-contiguous class mapping, train-only preprocessing, final-only test, AA, inference `split_id`, safe checkpoint loading, benchmark protocol grouping, scheduler atomic claim, cache validation, soft-delete 404, comparison dedupe, audit redaction, OIDC verified-email binding, session revocation, webhook SSRF, safe file responses, Docker sandbox, doctor isolation, personal-agent sensitive paths/CLI, task queue restart recovery, backup cross-check/restore protection, health probes, systemd permissions and release gate.

Useful commands:

```bash
# Backend syntax/import check
python -m compileall -q backend/hsi_platform

# Backend tests (same coverage gate as CI) and OpenAPI contract check
python -m pytest -q --cov=hsi_platform --cov-report=term-missing --cov-fail-under=55
python scripts/export_openapi.py --check

# Consistency inspection and retention preview
python scripts/check_consistency.py
python -m hsi_platform.cli prune --dry-run

# Frontend lint, tests, coverage, build, and UI smoke
cd frontend
npm run lint
npm test
npm run test:coverage
npm run build
npm run ui-smoke   # requires the API on 8010 or HISPLATFORM_URL

# API health, detailed health, security posture and metrics (after start)
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS http://127.0.0.1:8010/api/health/live
curl -fsS http://127.0.0.1:8010/api/health/ready
curl -fsS http://127.0.0.1:8010/api/health/detailed
curl -fsS http://127.0.0.1:8010/api/system
curl -fsS http://127.0.0.1:8010/metrics | head
```

Recommended next steps:

- Configure `inference:` per external adapter (none of the 19 adapters configures it yet) and verify on real models/datasets; unify external-adapter split alignment and result parsing.
- Real-GPU smoke runs for SVM/2D-CNN/3D-CNN/HybridSN training and inference, and double-click verification of the demo executable on a real Windows machine.
- Full E2E for form submission, drag-and-drop upload and personal API/workflow interactions (current Playwright is mainly page smoke).
- Backup/restore drills against MinIO, large data volumes and personal API key rotation, plus observation of retention behavior on a long-running database; verify cleanup of orphan objects left by MinIO rollback.
- Multi-node/PostgreSQL/load-balancing and centralized logging/Prometheus/Grafana integration: optional independent Worker/LB/PostgreSQL templates and [docs/scaling.md](docs/scaling.md) exist and require staging verification; database-level multi-tenant RLS and cloud autoscaling are not provided yet (currently one worker, SQLite single-writer, per-process rate limits/quota lock/budget reservations).
- End-to-end drills for real systemd/nginx installation, external OIDC providers and live SMTP delivery; object-storage encryption key rotation and restore drills.
- Methodology roadmap not implemented in this pass: active learning, K-fold/grouped/spatial cross-validation, uncertainty/calibration, SNV/SG/MSC/band-selection preprocessing chains, training resume/full data+code bundle snapshots, richer metrics/significance tests (see [docs/architecture.md](docs/architecture.md) section 10).

## Troubleshooting

| Symptom | Check |
| --- | --- |
| UI does not load / 404 | Ensure `scripts/start.sh` is running and use port 8010; inspect `var/logs/api.log`; build the frontend with `cd frontend && npm run build` |
| `/api` requests fail | Check the API on 8010 and confirm `.env` and the Vite proxy use the same port |
| MinIO fails to start | Inspect `var/logs/minio.log`; check ports 9000/9001; rerun `bash scripts/setup_minio.sh`; or use `HISPLATFORM_STORAGE_BACKEND=local` |
| Storage shows `local-fallback` | MinIO is unreachable and the platform fell back to `var/objects/`; restart after fixing MinIO; objects already written locally are not migrated |
| Disk warning / disk full | Inspect `storage.disk` (`percent_used`/`level`) and `storage.warnings` from `/api/storage`; clean old backups, `data/tmp`, `var/work`, or `var/cache`, or move data; preview retention with `python -m hsi_platform.cli prune --dry-run`; adjust `HISPLATFORM_DISK_WARN_PERCENT`/`HISPLATFORM_DISK_CRITICAL_PERCENT` or expand storage if still insufficient |
| Login returns 429 | Login failure rate limit triggered (default 5 failures in 15 minutes, 15-minute lockout); wait for `Retry-After` or have an admin verify the account; rate-limit state is in API process memory and resets on API restart; check `HISPLATFORM_LOGIN_*` settings |
| Regular API returns 429 | General API rate limit triggered (`general` 600/min, write `heavy` 60/min, `upload` 30/min); check `Retry-After`/`X-RateLimit-*` and wait, or adjust `HISPLATFORM_API_RATE_LIMIT_PER_MINUTE`/`HISPLATFORM_HEAVY_RATE_LIMIT_PER_MINUTE`/`HISPLATFORM_UPLOAD_RATE_LIMIT_PER_MINUTE` (0 disables a bucket; `HISPLATFORM_RATE_LIMIT_ENABLED=false` disables all); if all clients share one IP, confirm `HISPLATFORM_TRUSTED_PROXIES=127.0.0.1` and that nginx forwards `X-Forwarded-For`/`X-Real-IP` |
| API returns 413 / quota exceeded | Per-user storage quota (`HISPLATFORM_USER_STORAGE_QUOTA_GB`) exceeded (error includes used/quota/required); inspect `GET /api/auth/quota` breakdown, clean up or raise quota; model packages are checked at import but not counted in current usage; legacy shared data without an owner is not charged to personal quota |
| Personal API / AI workflow fails | `400`: not configured/disabled, API key decryption failed or validation error; re-save and test in "Agent → Personal API & billing"; `402`: monthly budget exhausted (UTC calendar month, configured currency); `404`: target paper/dataset/model/run missing; `502`: upstream LLM HTTP/network/response error; check base URL, model name, provider quota/network (error text redacts keys). Connection tests use the saved config and count toward billing; the external agent model gateway uses the same error style |
| `/metrics` returns 403/401/404 | 404 when `HISPLATFORM_METRICS_ENABLED=false`; with empty `HISPLATFORM_METRICS_TOKEN` only loopback is allowed and other sources get 403; with a token, missing/wrong Authorization Bearer returns 401 (`?token=` is not accepted so tokens never enter logs); nginx template only allows 127.0.0.1/::1 for `/metrics` (others 403). Same-host Prometheus should scrape `127.0.0.1:8010` with `authorization` |
| CSP / security headers / Orca issues | Security headers are enabled by default and `/orca*` paths skip CSP automatically; inspect browser console CSP errors and adjust `HISPLATFORM_CONTENT_SECURITY_POLICY` (keep `frame-src 'self'`, `connect-src 'self' ws: wss:` etc.) or temporarily set `HISPLATFORM_SECURITY_HEADERS_ENABLED=false` for troubleshooting; HSTS is only sent under HTTPS or `X-Forwarded-Proto: https`; `/api/system` `security.warnings` flags `auth_disabled`, `cookie_secure`, listening on `0.0.0.0`, metrics token, trusted proxies, rate limit and host runtime |
| Personal API key decryption fails after restore | `user_llm_configs.api_key_encrypted` depends on `HISPLATFORM_AGENT_SECRET_KEY` (Settings/`.env`/env) or `var/agent-llm.key`; verify the restored key matches the pre-backup one (mode 600, correct owner), otherwise users must re-save API keys; keep the key separately from database backups |
| Backup/restore refused or fails | Backup fails without writing a manifest if the database references objects missing from the object backup; restore requires API and Worker stopped (checks processes, `var/worker.lock`, `var/worker.pid`, tmux and `queued`/active runs); object snapshot failure aborts before DB changes; local object failure leaves existing objects untouched, MinIO rollback may leave new orphan objects requiring consistency review; see [docs/backup-restore.md](docs/backup-restore.md) |
| Object-store objects cannot be read/decrypted | Check that `HISPLATFORM_STORAGE_ENCRYPTION_KEY` or `var/storage-encryption.key` (mode 600) matches the value used at write time; losing the key makes encrypted objects unrecoverable — restore plaintext objects from a backup and re-encrypt; backup output itself is plaintext and needs backup volume/disk encryption; database-file encryption relies on OS/infrastructure disk encryption |
| MFA login fails | Sign in with a recovery code and re-bind MFA in account settings; admins should verify account status and server clock (TOTP needs clock sync); recovery codes and `mfa_secret_encrypted` are encrypted with the personal API key, so keep keys consistent after restore |
| OIDC SSO login fails | Check `HISPLATFORM_OIDC_ENABLED`, issuer, client ID/secret, redirect URI and provider settings; `HISPLATFORM_OIDC_SCOPES` must include `openid`; for admin mapping check the groups claim and `HISPLATFORM_OIDC_ADMIN_GROUP`; only `email_verified=true` emails bind existing accounts, unverified emails are neither stored nor matched, and usernames never auto-bind existing accounts (conflicts create suffixed accounts); only mock tests ran in this environment, so inspect logs against the real provider |
| Email/webhook notifications not sent | Check notification toggles and webhook URL/email in account settings, `HISPLATFORM_SMTP_*` settings, STARTTLS and network reachability; a webhook targeting loopback/private addresses is rejected by the SSRF guard (save 400/delivery failure) unless explicitly allowlisted via `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS` (host/IP/CIDR, comma-separated); redirects are not followed; inspect `HISPLATFORM_NOTIFICATION_TIMEOUT_SECONDS` and API logs; notification failure does not change run status |
| API token cannot access or lacks permission | Tokens have the `hsi_pat_...` format and the plaintext is shown only once at creation; check expiry/revocation, scopes and `Authorization: Bearer` format. `read` covers GET/HEAD/OPTIONS, `write` covers other methods, and `agent` is required for `/api/mcp` and `/api/agent/gateway/v1/*`; old `read,write` tokens cannot call MCP/gateway, so create a new "External agent access" token. Viewer tokens remain read-only (403 on writes); `/api/v1/...` aliases `/api/...` and returns `X-API-Version: v1` |
| External agent access fails | Verify the token has `agent` scope, the user is an editor, and this is not auth-disabled local mode; for `MCP 403 missing agent permission`, create a new token; for rejected write tools check role/viewer; gateway 400 is usually a non-OpenAI-compatible provider or missing personal API, 402 means monthly budget exhausted, 502 is an upstream error; for the stdio bridge check `HISPLATFORM_BASE_URL` reachability, token validity and Python version; see [docs/external-agent.md](docs/external-agent.md) |
| Duplicate scheduling or scheduler not running | Check `HISPLATFORM_EMBEDDED_SCHEDULER` (`false` requires independent `python -m hsi_platform.worker`); same-host exclusivity uses `var/worker.lock` (flock), and multi-host deployments must ensure a single Worker via orchestration; inspect `var/logs/worker.log`; stopping the Worker does not make the API take over automatically — restart the API or start another Worker |
| systemd/nginx deployment issues | Service failure: `journalctl -u hisplatform.service -n 100 --no-pager` and `var/logs/api.log`; check `--python`, user permissions and port conflicts; 502: `systemctl status hisplatform.service` and `curl http://127.0.0.1:8010/api/health`; after nginx changes run `sudo nginx -t && sudo systemctl reload nginx` or rerun `deploy/install-systemd.sh --with-nginx` (backs up the old config and restores on `nginx -t` failure); for an independent Worker use `--with-worker` or `systemctl status hisplatform-worker.service`; see [docs/scaling.md](docs/scaling.md) for multi-node/LB and [docs/deployment.md](docs/deployment.md) |
| `/api/health/ready`/`/readyz` returns 503 | Inspect `checks.database.ok` and `checks.object_store.ok` (response leaks no internals/secrets): check DB path/permissions/disk/migrations or MinIO service/credentials/bucket/`var/objects` permissions; `/api/health/live` still 200 means the API process itself is alive |
| Orca/model package/task retry returns 403, 409 or WS 1008 | Shared Orca APIs/proxy/WebSocket, MCP Orca tools and model-package import/doctor are admin-only; `retry_agent_task` is creator-or-admin; existing same-slug package/adapter returns 409 without overwrite (delete old package or use a new slug); researchers should use the platform agent or external agent |
| Dataset ingestion fails | Check supported suffixes, non-empty directory, and a 3-D cube; GT/cube spatial-size mismatches are rejected and must be fixed; non-contiguous GT class IDs map automatically (class counts keep original IDs); delete `var/cache/datasets/v<id>` to force re-materialization if the cache is corrupt |
| Reference protocol not found | Only Botswana, KSC, PaviaU, and WHU-Hi-LongKou are covered; use fixed-count/ratio/predefined masks for others |
| Run fails immediately | Check the run log and `var/logs/run_<id>.scheduler.log`; verify non-empty split, GT, and model/dataset compatibility |
| SVM inference fails | Confirm a native SVM model with a `best.joblib` checkpoint that is not from an imported/untrusted run (joblib is rejected before deserialization); new checkpoints include the train-fitted preprocessing transform, band and class metadata; legacy checkpoints without transforms refit full-scene and mark `legacy_refit`/`legacy_warning`, while legacy bare SVC checkpoints backtrack training config for PCA (`pca_components_source`) and refuse if unknown; checkpoint class count, `bands_in`/`bands` and `n_features_in_` are validated; if band counts mismatch, check training/inference datasets and PCA dimensions |
| CUDA OOM | Lower `batch_size`, `patch_size`, or PCA components; keep `HISPLATFORM_MAX_CONCURRENT_RUNS=1`; select an idle GPU |
| SQLite `database is locked` | Avoid multiple API/training writers; keep WAL and busy timeout; restart after stopping; do not edit the DB manually |
| Database migration / startup failure | Back up first with `bash scripts/backup.sh`; inspect `alembic_version` (current head `0005`), `migrations/`, and startup logs; fresh databases run `upgrade head`, legacy databases without `alembic_version` repair historical columns/indexes and `stamp 0001`; validate with `python -m pytest tests/test_migrations.py -q`; do not delete `alembic_version` or legacy tables by hand |
| Consistency check reports missing/orphan objects or unreferenced records | Back up first, then run `python scripts/check_consistency.py --json` for details; `--fix` only deletes unreferenced FileRecords whose objects are missing and never deletes object files or legacy tables; restore objects for referenced missing records from backup; orphan objects and legacy tables (such as `agent_sessions`/`agent_messages`) need manual review |
| External model inference fails | Confirm the adapter YAML has a top-level `inference:` block with `entry` and `capabilities.inference` is true; none of the 19 current adapters configures it, so external inference runs cannot be created yet; after configuring, inspect `command.json`, checkpoint path, `labels_glob`/`map_glob` outputs, label-map shape and `split_id` (without it only `full_scene_metrics` reference is written, not standard test metrics); verify on the real model |
| Cancellation does not finish | tmux mode kills the session; process mode sends SIGTERM then SIGKILL after 8 seconds; check `tmux ls` and wait for a polling cycle |
| External model fails | Check the YAML under `adapters/`; verify `source_path`/`entry`/`python_env` (or `python`); run doctor; inspect `command.json` and logs in the run work directory |
| Frontend changes do not appear | `start.sh` builds only when dist is missing; run `npm run build` manually and refresh |
| `pip freeze` shows a git warning | The repository has no initial commit yet, so editable-install VCS detection warns; runtime is unaffected. Commit to remove it |
| numpy version mismatch | The env has both `numpy-1.26.4.dist-info` and `numpy-2.2.6.dist-info`; runtime imports 2.2.6 while `pip list/freeze` may report 1.26.4; see `environment.txt` |

## Privacy, licensing, and data compliance

- **Do not commit**: `.env`, real MinIO/database credentials, access tokens (including `hsi_pat_...` personal API tokens and MCP/Agent/gateway config snippets containing them), SSH keys, sudo passwords, `HISPLATFORM_AGENT_SECRET_KEY`, `var/agent-llm.key`, `HISPLATFORM_STORAGE_ENCRYPTION_KEY`, `var/storage-encryption.key`, `HISPLATFORM_OIDC_CLIENT_SECRET`, `HISPLATFORM_SMTP_PASSWORD`, users' personal model API keys, raw datasets, checkpoints, SQLite databases, MinIO data directories, `var/`, and `data/tmp/`. These are gitignored.
- **Local credentials and personal API keys**: the MinIO keys in `.env.example` are local examples. Replace them outside a local machine and keep real credentials only in `.env` or environment variables. User API keys are stored as Fernet ciphertext in the database; the encryption key comes from `HISPLATFORM_AGENT_SECRET_KEY` or the auto-generated `var/agent-llm.key` (mode 600). Keep the environment value/key file separately from database backups; APIs only show the `****abcd` mask and logs/errors redact raw keys. The object-storage encryption key (`HISPLATFORM_STORAGE_ENCRYPTION_KEY` / `var/storage-encryption.key`, mode 600) likewise must be backed up separately; API tokens store only a digest and prefix and show plaintext once at creation; external-agent configs on users' machines should read the token from a local env var and never be committed; platform-agent chat sessions and messages are stored per user in the database.
- **Notification and SSO data**: notification settings contain a user's webhook URL and email; OIDC login stores `oidc_subject`, verified email (only when `email_verified=true`) and user profile data; SMTP/OIDC credentials live only in restricted environment configuration and are never written to the repository or logs; only configure genuinely required hosts/IP/CIDRs in `HISPLATFORM_NOTIFICATION_ALLOW_PRIVATE_HOSTS`; audit detail query parameters containing token/api_key/password are redacted, but review logs/audit before sharing.
- **Client error data**: `POST /api/client-errors` writes frontend error message/stack/component_stack/url into the audit log (`kind=client_error`, capped at 4000 characters); it never collects cookies/tokens/passwords/auth headers, but review audit logs before sharing because URLs/paths may contain sensitive information.
- **Dataset licenses**: Indian Pines, PaviaU, KSC, Botswana, WHU-Hi, Houston, and other datasets have their own citation and license terms. The platform does not ship datasets; users are responsible for compliance.
- **Code license**: the repository currently declares no open-source license. Add a `LICENSE` and verify dependency/external-repository compatibility before public distribution.
- **Third-party components**: MinIO is AGPLv3 (see upstream); PyTorch, scikit-learn, FastAPI, React, Vite, and others follow their upstream licenses. Do not commit the MinIO binary or large data files.
- **External repositories**: source snapshots of the 19 comparison models live in `vendor/models/compare/` without datasets, weights, or run outputs. Adapters and the container runtime use these copies; the original repositories stay read-only. Their code and licenses remain with their upstream projects; refresh with `python scripts/vendor_model_code.py --clean`.
- **Paper PDFs**: citation metadata lives in `backend/hsi_platform/data/model_literature.json`; PDFs are copied only to local `data/literature/` (gitignored) and are not redistributed. Respect the papers' copyright when using them.
- **Privacy and access control**: the API binds to `127.0.0.1` by default and includes local multi-user authentication (admin/researcher/viewer), MFA, OIDC SSO, personal API tokens, HttpOnly session cookies, login failure rate limiting, general API rate limiting, security headers and trusted proxies. Do not expose it directly to the public internet; for remote access use the same-host nginx + HTTPS deployment under `deploy/` (`HISPLATFORM_AUTH_COOKIE_SECURE=true`, `HISPLATFORM_HSTS_ENABLED=true`) or an SSH tunnel. Backups exclude `.env`, credentials, personal API encryption keys and object-storage encryption keys; logs may contain local paths, so review them before sharing.

## Related documents

- [Architecture (Chinese)](docs/architecture.md): components, data flows, 3NF schema, object-storage layout, evaluation correctness and security, security/observability/rate limits/quotas, personal API and workflows, external agent access (MCP/gateway), auth/ops, deployment, known limitations and roadmap.
- [Server deployment guide](docs/deployment.md): systemd/nginx/TLS/firewall/logrotate/scheduled backup/monitoring/alerting/rate-limit and quota tuning/upgrades/rollback/troubleshooting.
- [Scaling and multi-node deployment](docs/scaling.md): independent Worker, multi-API-node/load balancing, PostgreSQL extra, and boundaries (single Worker/SQLite single-writer/no RLS/sticky sessions).
- [External agent access](docs/external-agent.md): user-installed agents, personal API token scopes, MCP Streamable HTTP/stdio bridge, 121 semantic tools + generic REST discovery/invocation covering all platform functions, personal OpenAI-compatible model gateway, billing/budget boundaries, admin Orca boundaries, and troubleshooting.
- [SDK and CLI](sdk/README.md): `HSIClient`/`HSIClientError`, CLI commands, MCP stdio bridge, token usage, and error handling.
- [Backup, restore and consistency inspection](docs/backup-restore.md): backup scripts, `--keep`/`HISPLATFORM_BACKUP_BASE`, manifest validation, restore steps, consistency inspection, `--fix` risks, personal API/object-storage encryption key backup.
- [Deployment templates](deploy/README.md) and [script index](scripts/README.md): `deploy/` placeholders/install options and `scripts/` purpose/usage.
- [Changelog](CHANGELOG.md): Keep a Changelog entries for features/changes/security/fixes and test counts.
- [Model readiness matrix](docs/model-matrix.md): native/external smoke status, capabilities, and inference notes.
- [OpenAPI contract snapshot](docs/openapi.json): 118 paths (193295 bytes), verified by `scripts/export_openapi.py --check`.
- [Group meeting report materials (Chinese)](docs/report/组会汇报.md): talk outline, screenshots, and five diagrams (architecture, data flow, swimlane, use case, technical roadmap).
- [Group meeting slides (Chinese)](docs/report/HISplatform-组会汇报.pptx): 32 slides, default template, Microsoft YaHei, three-line tables; one page per screen (20) with a screenshot and short feature notes.
- [Environment snapshot](environment.txt): conda environment, Python/Node/MinIO versions, key packages.
- [Work log 001: platform skeleton and backend core (Chinese)](日志/001-平台骨架与后端核心.md)
- [Work log 002: frontend and interaction (Chinese)](日志/002-前端与交互.md)
- [Work log 003: database 3NF refactor (Chinese)](日志/003-数据库3NF重构.md)
- [Chinese README](README.zh-CN.md)
