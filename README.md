# HISplatform · Hyperspectral Image Classification Experiment Platform

English | [中文](README.zh-CN.md) | [Architecture (Chinese)](docs/architecture.md)

HISplatform is a local-first experiment platform for hyperspectral image (HSI) classification. It connects dataset ingestion, train/validation/test splitting, model training, metric/artifact tracking, and experiment comparison in one workspace. The backend is FastAPI + SQLite + MinIO; the frontend is React 19 + Vite 8 + Tailwind CSS 4, built with BoardUI free components (React Aria Components).

Version `0.1.0` targets single-machine experiments. The API binds to localhost by default, and the scheduler runs each training job in a dedicated tmux session, so browser/SSH disconnects or API restarts do not interrupt training. It includes local multi-user accounts, role-based permissions and user management, plus disk watermark alerts, SQLite/object-storage backup and restore, consistency inspection and retention cleanup, but no multi-node scheduling.

## Contents

- [Current status](#current-status)
- [Features](#features)
- [Architecture](#architecture)
- [Directory layout](#directory-layout)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [UI pages](#ui-pages)
- [Workflow](#workflow-dataset--split--run--compare)
- [Model integration status](#model-integration-status)
- [Database and object storage](#database-and-object-storage)
- [Adding an external adapter](#adding-an-external-adapter)
- [Testing and verification](#testing-and-verification)
- [Troubleshooting](#troubleshooting)
- [Privacy, licensing, and data compliance](#privacy-licensing-and-data-compliance)
- [Related documents](#related-documents)

## Current status

Implemented and verified:

- Dataset ingestion, versioning, class statistics, RGB/GT previews.
- Split methods (ratio, per-class fixed count, manual per-class counts, reference protocol, predefined masks), content fingerprints, and `.npz` persistence.
- Training for six native models: SVM, MLP, 1D-CNN, 2D-CNN, 3D-CNN, HybridSN.
- OA/AA/Kappa, per-class accuracy/F1/support, confusion matrices, checkpoints, and classification maps.
- Checkpoint-based inference for native PyTorch models and SVM (scikit-learn/joblib); all native models write `capabilities.inference=true`.
- Single-run and multi-seed run groups, queueing, cancellation, retry, and live logs (SSE).
- Comparison preview, saving, and JSON/CSV/Markdown export.
- Local authentication and roles (admin/researcher/viewer), login failure rate limiting, password hints, and `last_seen_at` write throttling.
- Disk watermark monitoring/alerts, SQLite/object-storage backup and restore, consistency inspection, and retention cleanup.
- Alembic migrations (baseline 0001, 42 business tables) with legacy-database compatibility; frontend vitest unit tests and an OpenAPI contract snapshot.

Current verification: synthetic dataset → split → native MLP training → metrics/checkpoints/classification map → inference; SVM joblib inference end to end; API endpoints respond; frontend TypeScript build, lint, and tests pass; backend pytest (115) and OpenAPI contract checks pass. Verification used isolated test databases/object directories; this documentation pass did not run training or modify data.

In progress / not finished:

- **External model adapters**: 19 external models are registered from `adapters/*.yaml` (CSPT/CSPT2, WD-SSMamba, six NoCode variants, DGFNet, SSEFN, HGTFN, SCMT, CSCANet, DBMGNet, SpectralFormer, SS-Mamba, Mamba-in-Mamba, IEEE TGRS GCN). All 25 models pass environment doctor (GCN uses the TensorFlow-compatible venv `$HOME/lab/.venvs/compare_tf`); all 19 external models have completed real one-epoch smoke runs on PaviaU, including CSPT, CSPT2, WD-SSMamba, six NoCode variants, DGFNet, SSEFN, HGTFN, SCMT, CSCANet, DBMGNet, SpectralFormer, SS-Mamba, Mamba-in-Mamba and GCN (CPU); native MLP/1D-CNN are also validated. Capability gaps (no checkpoint/map) are recorded in the model catalog. External inference is only an extension point today: none of the 19 adapters sets `inference.entry` (`capabilities.inference` is still false), so each model needs an `inference:` configuration and real-model verification.
- **Automated tests**: backend pytest has **115** tests (52 original + 63 new in this round: auth security 12, consistency inspection 13, migrations 10, retention 11, backup scripts 5, SVM inference 4, external inference 6, OpenAPI contract 2), covering the unified 5 GB upload limit, paper-archive count limit, ingestion (including ZIP/TAR dataset uploads and nested-directory extraction), split fingerprints, native training, API behavior, external adapters, Docker command construction, model-package import, the paper library (archives, deduplication, partition/keyword filters, full-text and fuzzy search), the knowledge graph/Obsidian export, and the new auth/inspection/migration/retention/SVM inference/external inference/OpenAPI cases. The frontend has **6 vitest files with 43 tests** (format/cx/tags/storage/papers meta/password-policy), and `npm run lint` reports 0 errors and 0 warnings; CI runs backend pytest + OpenAPI contract checks and frontend lint/test/build. Tests use `HISPLATFORM_ROOT_DIR` to isolate databases, objects, caches, logs and temp directories and never write the real `data/tmp`.
- **Schema migrations and legacy tables**: Alembic is wired in (`alembic.ini` + `migrations/`, baseline `0001` matching the 42 ORM business tables). `db.py init_db` runs `upgrade head` on an empty database, `create_all` + historical-column/index repairs + `stamp 0001` on a legacy database without `alembic_version`, and `upgrade head` when a revision is already recorded. A legacy local database may still contain unmanaged tables outside the ORM (such as historical empty `agent_sessions` and `agent_messages` tables), or unreferenced/missing FileRecords and orphan objects: the first upgrade does not delete those tables or objects, and the consistency check reports them; `--fix` only removes unreferenced FileRecords whose objects are missing, so legacy tables and orphan objects need manual review.

## Features

- **Dataset ingestion**: scan a local directory or upload `.mat`, `.npy`, `.npz`, `.tif/.tiff`, and official split masks; ZIP/TAR archives (`.zip`, `.tar`, `.tar.gz`, ...) are also accepted up to 5 GB each, safely extracted, and unwrapped from a single top-level folder. Auto-detect the 3-D cube and 2-D ground truth; compute class counts and labeled pixels; generate RGB/GT previews.
- **Versioned datasets**: each dataset can have multiple versions with shape, bands, dtype, class table, file list, and warnings.
- **Multi-dataset runs**: choose a model first, then select one or more compatible datasets; the same parameters and split policy are applied to each dataset as separate runs.
- **Splits**: automatic defaults, per-class ratios, per-class fixed counts, manual per-class train/val/test counts, existing splits, reference protocols, and predefined masks.
- **Split fingerprints**: splits are stored as `.npz` and hashed by content; identical splits are reused for reproducibility.
- **Native training**: SVM, MLP, 1D-CNN, 2D-CNN, 3D-CNN, HybridSN; PCA, patches, dihedral augmentation, AMP, cosine/step schedulers, and early stopping.
- **Per-epoch metrics**: OA, AA, Kappa, per-class accuracy/F1/support, and confusion matrices; metrics are committed every epoch and streamed to the UI.
- **Checkpoints and maps**: best/last checkpoints, full-scene classification maps, and native PyTorch/SVM checkpoint inference (SVM checkpoints store preprocessing metadata and remain compatible with legacy bare SVC checkpoints).
- **Run management**: single runs or multi-seed groups; notes; queueing, GPU selection, cancellation, retry, deletion.
- **Comparison**: choose a model, then filter its experiment records by dataset, date and parameters before selecting 2–8 runs; compare final metrics, curves, per-class accuracy, confusion matrices, maps and configuration differences, with split/dataset warnings.
- **Resource cost**: runs sample GPU memory/utilization, CPU and RAM peaks every 3 seconds; run detail shows the cost, and the scheduler uses the same model's historical GPU peak to avoid starting on a GPU without enough free memory.
- **Disk watermark monitoring**: `/api/system`, `/api/dashboard`, and `/api/storage` return disk usage, `level` (`ok`/`warning`/`critical`), and thresholds; `storage.warnings` carries Chinese alert text. Dashboard and Settings show disk status and a warning bar (default 85% warning, 95% critical).
- **Backup and restore**: `scripts/backup.sh` hot-backs-up SQLite (`.backup`, falling back to the Python backup API, plus `PRAGMA integrity_check`) and incrementally backs up local/MinIO objects with a `manifest.json`; `scripts/restore.sh` refuses to restore while the API is alive, validates manifest/integrity/SHA-256, takes a pre-restore snapshot, then restores the database and objects. See [docs/backup-restore.md](docs/backup-restore.md).
- **Consistency inspection**: `scripts/check_consistency.py` detects missing objects, orphan objects, unreferenced FileRecords, and unmanaged SQLite tables; it supports `--json` and `--fix`. `--fix` only deletes unreferenced FileRecords whose objects are missing and never deletes objects or extra tables.
- **Retention policy**: a background worker runs once at startup and every 6 hours to prune expired audit events (90 days), old `data/tmp` files (24 hours), old `var/logs` files (14 days, skipping `api.log`/`minio.log`), and stale `var/work/run_*` directories of terminal runs; preview with `python -m hsi_platform.cli prune --dry-run`.
- **Storage split**: SQLite stores metadata, indexes, parameters, and metrics; MinIO stores datasets, splits, checkpoints, maps, and logs. A local object-store fallback is available.
- **Model registry**: native and external models share one registry; external models are described by YAML adapters. Each model detail lists its paper (title, authors, venue, DOI) and a local PDF when available.
- **External model inference extension point**: adapter YAML supports an optional top-level `inference:` block (entry, checkpoint flag, overridable CLI flags, label-map/classification-map globs). A model's `capabilities.inference` is true only when `inference.entry` is configured, which is required to create an inference run. All 19 existing adapters currently leave `inference` unconfigured, so external inference remains an extension point that needs per-model configuration and real verification.
- **Paper library**: a sidebar library for the literature you read. Upload a single PDF or a ZIP/TAR archive containing several PDFs (up to 5 GB per file or archive, 10,000 PDFs per archive); during upload the platform fills title, authors, venue, year, DOI, abstract and a coarse CAS partition from the PDF, filename and Crossref/arXiv (blank fields only). The platform verifies PDF file SHA-256, text fingerprints, DOI, normalized titles and near-identical titles, so identical files or identical document text are never stored twice; a "check duplicates" report lists any matches. Filter by journal, year, partition, tags, reading status and favorites. Keywords are extracted from titles, abstracts and PDF text, shown on cards and details; clicking a keyword on a card fills the search box. Search covers title, authors, venue, keywords, abstract, notes and the PDF full text, with fuzzy matching for title/author/venue typos, and the PDF can be read on its detail page.
- **Paper knowledge graph and knowledge base**: the sidebar "Knowledge" page builds a live graph of papers, authors, venues, tags, keywords, years and CAS partitions. An Obsidian-style force layout renders on canvas: drag any node and its neighbours follow in real time, pan the canvas, zoom with the wheel, auto-avoid label overlaps, and fit the view. Filter node types, click a node for connected papers, search and page through the entity index; the graph is re-checked every 15 seconds. Export an Obsidian-compatible Markdown vault (YAML frontmatter, `[[wikilinks]]`, Obsidian tags) and open the folder in Obsidian to get the same relationship graph.
- **AI agent (Orca)**: the sidebar "Agent" page embeds Orca's own complete web client (install and run [Orca](https://orca.dev/download) locally). The platform detects the runtime, registers the repository, issues the pairing link, hosts the iframe, and proxies Orca HTTP/WebSocket under `/orca/`, so the browser only needs the platform port; sessions, model/CLI routing, tool calls, terminals, workspaces, permissions, plugins and automation all come from Orca. The available agents are whatever `orca agent installed` reports (Claude, Codex, OpenCode, ...). The four automatic flows (upload-time paper enrichment, model-package adaptation, dataset bridges, unsupported-dataset loader changes) run on **ZCode + DeepSeek** background tasks by default; the Settings page can switch each one to the legacy backend implementation or turn it off. Orca starts/stops with the platform, while an already-running instance is only attached and never stopped. ZCode is used only by the background task worker; this ZCode build's interactive TUI fails on a `.ts` source, so use Claude/Codex/OpenCode for manual Orca chats.
- **Model assets**: every successful training run creates an immutable model asset bound to its best checkpoint. Model assets are the trained weight products; experiment records are the execution history (including failed and inference runs). Groups are keyed by base model; code variants are listed first, followed by assets grouped by dataset/seed/parameters. Renaming never overwrites older assets.
- **Container runtime**: external models can run in a Docker image built from the working conda environment, isolating cross-repository Python/CUDA dependencies.
- **Database migrations**: Alembic (`alembic.ini` + `migrations/`, baseline `0001` for the 42 ORM business tables); fresh databases run `upgrade head`, legacy databases repair historical columns/indexes and `stamp 0001`, and versioned databases upgrade to head.
- **Drag and drop**: drop dataset files anywhere on the Datasets page to ingest; drop a model `.zip` with `adapter.yaml` (up to 5 GB) to register an adapter.
- **BoardUI interface system**: BoardUI free components and design tokens (sidebar, stat cards, tables, forms, modals, toasts, charts, auth card), with a fixed sidebar, centered content, clear hierarchy, right-aligned numbers, semantic colors, light/dark themes, and a mobile drawer.
- **Sidebar global search**: search runs by name, model, dataset or notes, plus models, datasets, model assets and papers, with direct links; `Ctrl/⌘ + L` focuses the search field.
- **Multi-user and permissions**: admin/researcher/viewer roles; the first visit creates an administrator; add users, change roles, deactivate accounts, and reset passwords; runs show their creator and viewers cannot modify platform data. Login failures use an IP + username sliding-window limiter (default 5 failures in 15 minutes, 15-minute lockout, returning 429 + `Retry-After`); login, account, and user-management pages show a shared password hint; `last_seen_at` writes are throttled to 300 seconds.
- **Audit logs**: admins open Audit logs from the team menu; login, logout, page-data reads (GET), and all write requests (POST/PUT/PATCH/DELETE) record user, role, path, result, IP, duration, and timestamp; repeated GETs for the same user/path/query within 5 minutes are merged; filter by user, method, result and date.

## Architecture

```text
Browser
  │  React SPA (frontend, React 19/Vite 8/Tailwind 4/BoardUI)
  ▼
FastAPI (backend/hsi_platform)
  ├─ SQLite (var/hsi.db): metadata, parameters, metrics, indexes (managed by Alembic)
  ├─ MinIO (bucket: hsi-platform) / local object store: datasets, splits, checkpoints, maps, logs
  ├─ RunScheduler (thread inside the API process): queue, concurrency, GPU choice, cancellation
  ├─ RetentionWorker (thread inside the API process): runs at startup and cleans up every 6 hours
  └─ runner (python -m hsi_platform.runner, inside tmux session hsi-run-<id>)
       ├─ native training/inference (training/, PyTorch and SVM joblib)
       └─ external model subprocess (services/runner_external.py + adapters/*.yml, optional inference entry)
```

See [docs/architecture.md](docs/architecture.md) for the full component description, data flows, the 42-table 3NF schema, and the object-storage layout. The architecture document is currently in Chinese.

## Directory layout

```text
HISplatform/
├── backend/hsi_platform/
│   ├── main.py                 # FastAPI app, static frontend, SPA fallback, background workers
│   ├── config.py               # pydantic-settings (HISPLATFORM_*, disk/login/retention thresholds)
│   ├── db.py                   # SQLite engine, sessions, PRAGMAs, Alembic init/legacy repair
│   ├── models.py               # SQLAlchemy 3NF models (42 tables)
│   ├── schemas.py              # request/response models
│   ├── runner.py               # per-run subprocess entry point (training/inference dispatch)
│   ├── catalog.py              # known datasets and class names
│   ├── data/reference_protocols.json
│   ├── api/                    # system/datasets/models/runs/groups/comparisons/papers/files/auth/users/agent
│   ├── services/               # object store, ingest, splits, queue, adapters, records, comparison, papers, agent, maintenance, retention
│   └── training/               # native models, pipeline, trainer, inference, metrics
├── frontend/
│   ├── components/             # BoardUI free components (source-owned)
│   ├── pages/                  # Dashboard/Datasets/Models/Papers/Knowledge/Agent/Runs/NewRun/Compare/...
│   ├── lib/                    # REST + SSE client, disk-storage helper and formatters
│   ├── src/                    # AppFrame layout, charts, runs table, DiskWarning, UI helpers
│   ├── scripts/ui-smoke.mjs    # Playwright UI verification
│   ├── styles/globals.css      # BoardUI design tokens
│   ├── vitest.config.ts        # vitest config (npm test)
│   └── vite.config.ts          # dev port 5174, proxy /api -> 127.0.0.1:8010
├── adapters/                   # external model YAML adapters (point at vendored source)
├── vendor/models/              # source snapshots of the 19 external models (no data/weights/outputs)
├── alembic.ini                 # Alembic config (database URL resolved from config.py)
├── migrations/                 # Alembic scripts (baseline 0001, 42 business tables)
├── scripts/                    # env, MinIO, start/stop, ingest, backup/restore, check_consistency, export_openapi
├── tests/                      # pytest automated tests (115 tests)
├── .github/workflows/ci.yml    # CI: backend pytest + OpenAPI check; frontend lint/test/build
├── docs/
│   ├── architecture.md         # architecture, data flows, 3NF, object-storage layout
│   ├── backup-restore.md       # backup, restore and consistency inspection
│   ├── model-matrix.md         # model readiness and capability matrix
│   ├── openapi.json            # OpenAPI contract snapshot (81 paths)
│   └── report/                 # group meeting report (Chinese): outline, screenshots, diagrams
├── 日志/                       # numbered work logs (Chinese)
├── var/                        # runtime data (gitignored, including backups/)
├── data/
│   ├── dataset/                # project-local dataset copies (gitignored)
│   ├── literature/             # local model-paper PDFs (gitignored)
│   └── tmp/, cache/            # upload staging/cache
├── pyproject.toml
├── environment.txt
└── README.md / README.zh-CN.md
```

`var/`, `data/tmp/`, `.env`, `*.db`, `frontend/dist/`, and `node_modules/` are gitignored and must not be committed.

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

### Backup, restore, and consistency inspection

```bash
# Back up SQLite and object storage to var/backups/<UTC timestamp>/
bash scripts/backup.sh

# Stop the platform before restoring; restore refuses to run while the API is alive
bash scripts/stop.sh
bash scripts/restore.sh var/backups/<UTC timestamp>

# Read-only inspection (--json for machine-readable output; --fix only removes unreferenced FileRecords with missing objects)
python scripts/check_consistency.py
python scripts/check_consistency.py --json

# Preview retention cleanup (expired audit events, data/tmp, old logs, terminal-run work dirs)
python -m hsi_platform.cli prune --dry-run
```

See [docs/backup-restore.md](docs/backup-restore.md) for detailed steps, `manifest.json` validation, pre-restore snapshots, local/MinIO differences, and `--fix` risks. The retention worker runs once at API startup and every 6 hours afterwards; defaults are listed under Configuration. Backups exclude `.env` and credentials.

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

`config.py` defaults to port 8000; the local `.env` sets 8010 and both `start.sh` and `dev.sh` load it. Disk watermarks, login limits, and retention thresholds can be overridden in `.env` and take effect after an API restart; login rate-limit state lives in API process memory and resets on restart.

## UI pages

| Page | Path | Main functions |
| --- | --- | --- |
| Dashboard | `/` | Dataset/model/run counts, storage and GPU status, disk usage status and alert bar, recent/running/best runs, contribution heatmap switchable by user, current queue with click-switch between scheduler queue and tmux sessions plus owning users |
| Datasets | `/datasets` | Search, ingest from source, upload files or ZIP/TAR archives (auto-extracted), previews; cards show the dataset publish time; admins can delete a dataset from its detail page |
| Dataset detail | `/datasets/:id` | Versions, shape/bands/classes, publish time, RGB/GT preview, source paper, files, splits, class name display (rename via PATCH API only) |
| Models | `/models` | Group by family; code variants per base model; cards show journal and year; filter by keyword, journal, and publication year; sync registry and doctor; admins can delete a model (hidden from the library, history kept) |
| Model detail | `/models/:id` | Source, entry, Python, adapter, capabilities, run history, and the model paper (title/authors/venue/DOI, local PDF when available) |
| Paper library | `/papers` | Upload a single PDF or a ZIP/TAR archive with automatic metadata and CAS partition detection; the platform deduplicates by file SHA-256, text fingerprint, DOI and title and offers a duplicate report; import existing files from `data/literature/`; filter by journal, year, partition, tags, reading status and favorites; keywords are extracted automatically, shown on cards/details, and clicking a card keyword fills the search box; search title, authors, venue, keywords, abstract, notes and PDF full text with fuzzy matching; 18 papers per page; favorite, edit or delete from each card |
| Agent | `/agent` | Embeds Orca's own complete web client (Claude / Codex / OpenCode, terminals, worktrees, plugins); platform runtime detection, repository registration and pairing link; controlled paper-enrichment, dataset-bridge and model-diagnosis APIs |
| Knowledge | `/knowledge` | Live paper–author–venue–tag–keyword–year–partition graph; Obsidian-style force canvas with draggable nodes, neighbour following, pan/zoom and label avoidance; node-type filters, node details, searchable/paginated entity index; re-checks every 15 seconds; export an Obsidian-compatible Markdown vault |
| Paper detail | `/papers/:id` | Embedded PDF reader; switch reading status, favorite, edit metadata, edit/save reading notes; open the source, download the PDF, or delete |
| Runs | `/runs` | Model-first filters by dataset/date/status; search covers name, model, dataset and notes; a collapsible form supports multiple parameter conditions (AND); clickable headers sort ascending/descending, and created time is shown with full date and seconds; model/dataset and notes are separate columns, with a multi-select column picker remembered locally; admins can multi-select and batch delete, with a 5-second confirmation countdown |
| New run | `/runs/new` | Model-family filter and model first, then one or more compatible datasets (one experiment set per dataset), split, parameters, seed/repeats, device, notes |
| Run detail | `/runs/:id` | Metrics, resource cost (GPU memory/utilization, CPU/RAM peaks), curves, per-class accuracy, confusion matrix, artifacts, logs, cancel/retry/delete, capability-gated inference button (native PyTorch/SVM, or external models with `inference.entry`) |
| Group detail | `/groups/:id` | Multi-seed mean/std/min/max and runs |
| Compare | `/compare`, `/compare/:id` | Compare runs/groups: metrics, curves, per-class heatmap, confusion matrices, maps, config diff; save/export |
| My account | `/account` | Current user profile: display name and password (shows the shared password hint) |
| Users & permissions | `/users` | Admin only: account list, add users, roles/status, password reset (shows the shared password hint) |
| Audit logs | `/audit-logs` | Admin only: login/logout, page reads and write-operation audit trail with user/method/result/time filters |
| Settings | `/settings` | System info, storage, disk watermark status and alert bar, model sync |

## Workflow (dataset → split → run → compare)

1. **Dataset**: upload files or archives, or ingest a local dataset directory. Raw datasets are copied into the project at `data/dataset/` (`HISPLATFORM_DATASET_SOURCE_ROOT`, gitignored); files are copied into object storage, and rebuildable materialized caches remain under `var/cache`. Check shape, class count, labeled pixels, previews, and warnings.
2. **Split**: create a per-class fixed-count, per-class ratio, manual per-class train/val/test, reference-protocol, or predefined-mask split. In manual mode, leaving the test count blank assigns the class remainder to test. Without an independent validation set, the platform can reuse the training set as validation, but records `val_is_train=True` and does not select epochs on the test set.
3. **Run**: choose a model (optional family filter), then one or more compatible datasets; selecting several datasets creates one experiment set per dataset. Then choose the split; model architecture parameters stay in section 3, while training parameters, seed/repeats, device, notes are grouped in section 4 (Experiment settings). If no split is selected, the backend creates/reuses one: reference protocol for Botswana, KSC, PaviaU, and WHU-Hi-LongKou; 10% train / 10% validation stratified ratio for other datasets. The run is queued and executed by the scheduler in a dedicated tmux session; closing the browser or SSH does not interrupt it. Multi-seed runs are grouped automatically. The dashboard “Current queue” switches by click between the scheduler queue and all tmux sessions, showing the owning user.
4. **Inspect**: watch live logs and per-epoch metrics; after completion, inspect checkpoints, confusion matrix, classification map, and configuration. Cancel, retry, or delete as needed.
5. **Infer**: for models declaring inference capability, launch an inference run from a checkpoint; it creates a new run linked by `parent_run_id`. Native PyTorch and SVM work directly; external models need an `inference.entry` in their adapter YAML (none of the 19 current adapters sets it yet).
6. **Compare**: select completed runs or groups; review metrics, curves, per-class results, confusion matrices, maps, and config differences; save and export.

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
- UI: `/model-assets`, grouped by base model, filterable by base model, dataset, date and keyword, with expandable code variants and experiment records (dataset/seed/parameters); API: `GET /api/model-assets/groups`, `GET/PATCH/DELETE /api/model-assets` with `model_id`, `base_model`, `dataset_id`, `date_from`, `date_to`, and `q` filters; historical records keep `stage` for API queries.

### Containerized external models

```bash
./scripts/build_model_image.sh
# then set in .env:
HISPLATFORM_MODEL_RUNTIME=docker
HISPLATFORM_DOCKER_IMAGE=hsi-model-runner:cu118
HISPLATFORM_DOCKER_PYTHON=/opt/env/bin/python
./scripts/start.sh
```

The image uses the locally available `ubuntu:24.04` base plus a conda-pack of `Mamba_test`; CUDA user-space libraries come from the conda env and the NVIDIA runtime injects the driver. It is built and verified locally (15.9GB, CUDA available). Runs use `docker run --gpus all`, mount the platform root and external repo (read-only), and keep the source repositories untouched. The local user is now in the docker group; scripts auto re-exec via `sg docker` when the current shell has stale groups. GCN stays on the host TF venv; its GPU path is limited by TensorFlow/CUDA compatibility and defaults to CPU.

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
  - `admin`: user management, model sync, all create/update/delete actions;
  - `researcher`: datasets, model packages, runs and comparisons, but no user management;
  - `viewer`: read-only across datasets, runs, comparisons, models and literature.
- **Login**: `POST /api/auth/login` sets an HttpOnly session cookie (7 days by default). Failed logins use three in-memory sliding-window buckets (client IP + lowercase username, global username, global IP): defaults are 5 failures per (IP, username), 5 per username globally, and 20 per IP globally in 15 minutes (`HISPLATFORM_LOGIN_MAX_FAILURES` / `HISPLATFORM_LOGIN_USERNAME_MAX_FAILURES` / `HISPLATFORM_LOGIN_IP_MAX_FAILURES`), with a 15-minute lockout; blocked attempts return 429 with `Retry-After`, and a successful login clears the (IP, username) and username counters (the IP bucket is kept to prevent resetting spraying counters with a self-owned account).
- **Password hint**: `/api/auth/status` returns `password_hint` (at least 8 characters, 12+ recommended with mixed case, digits and symbols); login, administrator setup, account, and user-management pages display it.
- **Session activity**: `user_sessions.last_seen_at` is updated on requests but throttled by `HISPLATFORM_LAST_SEEN_UPDATE_SECONDS` (default 300 seconds) to avoid high-frequency SQLite writes.
- **User management**: admins open the dedicated “Users & permissions” page from the bottom-left team menu to add users, change roles, deactivate accounts and reset passwords; it is not a separate sidebar nav item. Clicking the avatar opens “My account” directly.
- **Audit logs**: admins open the “Audit logs” page from the team menu. Login, logout, page-data reads (GET) and every write request (POST/PUT/PATCH/DELETE) record the user, role, path, result, IP, duration and timestamp. Repeated GETs for the same user/path/query within 5 minutes are merged to avoid polling noise; filterable by user, method, result and date.
- **Shared lab data**: datasets and models are shared by authenticated users; runs show their creator. Every write is checked on the backend, not only hidden in the UI.
- **API**: `/api/auth/*` and `/api/users` handle authentication; all other `/api/*` routes require a session, while `/api/health` stays public.
- Passwords use salted PBKDF2-SHA256 hashes; users and sessions live in `users` / `user_sessions`; no plaintext password is stored in configuration.

## Project boundaries and read-only sources

- **Original data is read-only**: external datasets, model repositories, and historical result directories are only read during copy/import; the running platform uses `data/dataset` and `vendor/models/compare`, and never writes back to the originals.
- **Model source copies**: the 19 external model repositories are copied to `vendor/models/compare/`; adapters and containers use the copies. Future model changes go into the copies only.
- **Results stay in the project**: SQLite at `var/hsi.db`, MinIO objects at `var/minio-data/`, run work directories at `var/work/`, caches and logs at `var/cache/` and `var/logs/`. All are project-local and gitignored.
- **Historical results are copied, not referenced**: metrics go into the project database, while result files, logs, maps and checkpoints are copied into the project MinIO; source result directories stay untouched.
- **The container is environment-only**: `hsi-model-runner:cu118` provides Python/CUDA dependencies; it neither contains nor modifies the original model repositories.

## Database and object storage

### Database

- SQLite at `var/hsi.db`; WAL mode and foreign keys enabled.
- 42 ORM business tables normalized to 3NF: files; datasets/versions/classes/files; splits/params/class stats/presets; models/params/defaults/capabilities/attributes; run groups/runs/params/tags/summaries/metrics/per-class metrics/confusion/artifacts/checkpoints/resources; papers/tags/content; users/sessions; comparisons/links/options; audit events; agent adaptation tasks, platform settings.
- Arrays and binaries are not stored in the database; the DB stores object keys, SHA-256, sizes, parameters, and metrics.
- Migrations: `alembic.ini` + `migrations/` (baseline `0001`, matching the 42 ORM tables). `init_db()` runs `upgrade head` on an empty database, repairs historical columns and stamps a legacy database without `alembic_version`, and upgrades versioned databases. Legacy tables outside the ORM (such as the empty `agent_sessions` and `agent_messages` tables), 4 unreferenced FileRecords with missing objects, and 4 orphan objects are not removed automatically; `scripts/check_consistency.py` reports them, and `--fix` only deletes unreferenced FileRecords whose objects are missing, leaving legacy tables and orphan objects for manual review.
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
6. Click “Sync models” in the UI, then run the model doctor. Inspect `models.status` and `status_detail`.
7. Select the model in a new run and ensure `supported_datasets` matches.
8. Validate the command, log parsing, result JSON, and artifact upload on a small dataset/short run before scaling up.
9. To support external inference, add a top-level `inference:` block and at least set `entry` (relative to `source_path`). You may override `checkpoint_flag` (default `--checkpoint`), `dataset_flag`, `data_root_flag`, `seed_flag`, `device_flag`, `device_mode`, `output_flag`, `run_id_flag`, `output_subdir`, `fixed_args`, `labels_glob` (default `**/classification_labels.npy`), and `map_glob`. The entry must write a 2-D integer label map (0 = background, 1..C = classes) or a classification-map PNG; the platform validates the shape, computes metrics against the dataset GT, and uploads artifacts. Sync models and verify on the real model after configuring it.

Caveats:

- Some external repositories write to hard-coded output directories. `runner_external.py` searches the requested output directory first and falls back to the repository, but the adapter should still set `output_flag` correctly.
- External logs need parseable epoch lines (for example `epoch 1 loss=... OA=...`) for per-epoch metrics; otherwise only the final result is recorded.
- Python interpreter paths are environment-specific. Do not commit machine-specific absolute paths to a public repository.
- External inference is currently only an extension point: all 19 adapters leave `inference:` unconfigured and `capabilities.inference` is false, so creating an external inference run is rejected; do not assume every external model supports inference.
- All 19 adapters have PaviaU one-epoch smoke records, but repositories differ in data layout, outputs, and logs; `doctor` passing, a model showing `ready`, or a single smoke run does not prove a given scenario works. Validate a full training run on a small dataset/short run first, and configure/verify `inference:` individually when inference is needed.

## Testing and verification

Backend pytest has **115** tests (52 original + 63 new in this round: auth security 12, consistency inspection 13, migrations 10, retention 11, backup scripts 5, SVM inference 4, external inference 6, OpenAPI contract 2), covering the unified 5 GB upload limit, paper-archive count limit, ingestion (including ZIP/TAR dataset uploads and nested-directory extraction), split fingerprints, native training, API behavior, external adapters, Docker command construction, model-package import, the paper library (archives, deduplication, partition/keyword filters, full-text and fuzzy search), the knowledge graph/Obsidian export, and the new auth/inspection/migration/retention/SVM inference/external inference/OpenAPI cases. The frontend has **6 vitest files with 43 tests** (format/cx/tags/storage/papers meta/password-policy), and `npm run lint` reports 0 errors and 0 warnings. GitHub Actions CI (`.github/workflows/ci.yml`) runs backend Python 3.10 + CPU torch + pytest + OpenAPI contract check, and frontend Node 22 + `npm ci` + lint + test + build on push/PR.

Existing verification:

- Synthetic dataset → split → native MLP training → metrics/checkpoints/classification map → inference.
- SVM joblib checkpoint inference end to end (`tests/test_svm_inference.py`).
- API endpoint responses (`/api/health`, dataset/model/run/comparison endpoints).
- Frontend build: `cd frontend && npm run build` (`tsc -b` + Vite).
- Frontend tests and lint: `cd frontend && npm test`, `npm run lint`.
- OpenAPI contract snapshot: `docs/openapi.json` (81 paths), checked against the current FastAPI schema with `python scripts/export_openapi.py --check`.
- Playwright UI smoke: `cd frontend && npm run ui-smoke`, checking all pages, model/dataset details, comparison results, import modal, mobile navigation, and horizontal overflow; screenshots and the report go to `var/ui-smoke/`.
- DB/ORM and migration consistency: `models.py` defines 42 ORM business tables matching `Base.metadata`; Alembic baseline `0001` matches them, and `tests/test_migrations.py` covers upgrade/downgrade and legacy stamping.
- Consistency inspection: `python scripts/check_consistency.py` checks missing objects, orphan objects, unreferenced FileRecords, and unmanaged tables. A legacy local database may report `agent_sessions`/`agent_messages` (empty tables), 4 unreferenced FileRecords with missing objects, and 4 orphan objects; `--fix` only removes the unreferenced FileRecords.
- Test isolation: `tests/conftest.py` uses `HISPLATFORM_ROOT_DIR` (with legacy `HISPLATFORM_ROOT` compatibility) to isolate test databases, objects, caches, logs, and temp directories, so tests never write the real `data/tmp`.

Useful commands:

```bash
# Backend syntax/import check
python -m compileall -q backend/hsi_platform

# Backend tests and OpenAPI contract check
python -m pytest -q
python scripts/export_openapi.py --check

# Consistency inspection and retention preview
python scripts/check_consistency.py
python -m hsi_platform.cli prune --dry-run

# Frontend lint, tests, build, and UI smoke
cd frontend
npm run lint
npm test
npm run build
npm run ui-smoke   # requires the API on 8010

# API health check (after start)
curl -fsS http://127.0.0.1:8010/api/health
```

Recommended next steps:

- Configure `inference:` per external adapter (none of the 19 adapters configures it yet) and verify on real models/datasets.
- Real-GPU smoke runs for SVM/2D-CNN/3D-CNN/HybridSN training and inference, and double-click verification of the demo executable on a real Windows machine.
- Frontend E2E tests for form submission and drag-and-drop upload interactions.
- Backup/restore drills against the MinIO backend and a large dataset, plus observation of retention behavior on a long-running database.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| UI does not load / 404 | Ensure `scripts/start.sh` is running and use port 8010; inspect `var/logs/api.log`; build the frontend with `cd frontend && npm run build` |
| `/api` requests fail | Check the API on 8010 and confirm `.env` and the Vite proxy use the same port |
| MinIO fails to start | Inspect `var/logs/minio.log`; check ports 9000/9001; rerun `bash scripts/setup_minio.sh`; or use `HISPLATFORM_STORAGE_BACKEND=local` |
| Storage shows `local-fallback` | MinIO is unreachable and the platform fell back to `var/objects/`; restart after fixing MinIO; objects already written locally are not migrated |
| Disk warning / disk full | Inspect `storage.disk` (`percent_used`/`level`) and `storage.warnings` from `/api/storage`; clean old backups, `data/tmp`, `var/work`, or `var/cache`, or move data; preview retention with `python -m hsi_platform.cli prune --dry-run`; adjust `HISPLATFORM_DISK_WARN_PERCENT`/`HISPLATFORM_DISK_CRITICAL_PERCENT` or expand storage if still insufficient |
| Login returns 429 | Login failure rate limit triggered (default 5 failures in 15 minutes, 15-minute lockout); wait for `Retry-After` or have an admin verify the account; rate-limit state is in API process memory and resets on API restart; check `HISPLATFORM_LOGIN_*` settings |
| Dataset ingestion fails | Check supported suffixes, non-empty directory, and a 3-D cube; inspect warnings; fix GT shape mismatches |
| Reference protocol not found | Only Botswana, KSC, PaviaU, and WHU-Hi-LongKou are covered; use fixed-count/ratio/predefined masks for others |
| Run fails immediately | Check the run log and `var/logs/run_<id>.scheduler.log`; verify non-empty split, GT, and model/dataset compatibility |
| SVM inference fails | Confirm a native SVM model with a `best.joblib` checkpoint; new checkpoints include PCA/band metadata, while legacy bare SVC checkpoints walk backtracking through the checkpoint/parent run to the training config to read PCA settings (see `pca_components_source` in the log) and refuse inference if still unknown instead of defaulting to 0; the checkpoint class count is also validated against the inference dataset classes; if band counts mismatch, check that training and inference use consistent datasets/PCA dimensions |
| CUDA OOM | Lower `batch_size`, `patch_size`, or PCA components; keep `HISPLATFORM_MAX_CONCURRENT_RUNS=1`; select an idle GPU |
| SQLite `database is locked` | Avoid multiple API/training writers; keep WAL and busy timeout; restart after stopping; do not edit the DB manually |
| Database migration / startup failure | Back up first with `bash scripts/backup.sh`; inspect `alembic_version`, `migrations/`, and startup logs; fresh databases run `upgrade head`, legacy databases without `alembic_version` repair historical columns/indexes and `stamp 0001`; validate with `python -m pytest tests/test_migrations.py -q`; do not delete `alembic_version` or legacy tables by hand |
| Consistency check reports missing/orphan objects or unreferenced records | Back up first, then run `python scripts/check_consistency.py --json` for details; `--fix` only deletes unreferenced FileRecords whose objects are missing and never deletes object files or legacy tables; restore objects for referenced missing records from backup; orphan objects and legacy tables (such as `agent_sessions`/`agent_messages`) need manual review |
| External model inference fails | Confirm the adapter YAML has a top-level `inference:` block with `entry` and `capabilities.inference` is true; none of the 19 current adapters configures it, so external inference runs cannot be created yet; after configuring, inspect `command.json`, checkpoint path, `labels_glob`/`map_glob` outputs, and label-map shape; verify on the real model |
| Cancellation does not finish | tmux mode kills the session; process mode sends SIGTERM then SIGKILL after 8 seconds; check `tmux ls` and wait for a polling cycle |
| External model fails | Check the YAML under `adapters/`; verify `source_path`/`entry`/`python_env` (or `python`); run doctor; inspect `command.json` and logs in the run work directory |
| Frontend changes do not appear | `start.sh` builds only when dist is missing; run `npm run build` manually and refresh |
| `pip freeze` shows a git warning | The repository has no initial commit yet, so editable-install VCS detection warns; runtime is unaffected. Commit to remove it |
| numpy version mismatch | The env has both `numpy-1.26.4.dist-info` and `numpy-2.2.6.dist-info`; runtime imports 2.2.6 while `pip list/freeze` may report 1.26.4; see `environment.txt` |

## Privacy, licensing, and data compliance

- **Do not commit**: `.env`, real MinIO/database credentials, access tokens, SSH keys, sudo passwords, raw datasets, checkpoints, SQLite databases, MinIO data directories, `var/`, and `data/tmp/`. These are gitignored.
- **Local credentials**: the MinIO keys in `.env.example` are local examples. Replace them outside a local machine and keep real credentials only in `.env` or environment variables.
- **Dataset licenses**: Indian Pines, PaviaU, KSC, Botswana, WHU-Hi, Houston, and other datasets have their own citation and license terms. The platform does not ship datasets; users are responsible for compliance.
- **Code license**: the repository currently declares no open-source license. Add a `LICENSE` and verify dependency/external-repository compatibility before public distribution.
- **Third-party components**: MinIO is AGPLv3 (see upstream); PyTorch, scikit-learn, FastAPI, React, Vite, and others follow their upstream licenses. Do not commit the MinIO binary or large data files.
- **External repositories**: source snapshots of the 19 comparison models live in `vendor/models/compare/` without datasets, weights, or run outputs. Adapters and the container runtime use these copies; the original repositories stay read-only. Their code and licenses remain with their upstream projects; refresh with `python scripts/vendor_model_code.py --clean`.
- **Paper PDFs**: citation metadata lives in `backend/hsi_platform/data/model_literature.json`; PDFs are copied only to local `data/literature/` (gitignored) and are not redistributed. Respect the papers' copyright when using them.
- **Privacy and access control**: the API binds to `127.0.0.1` by default and now includes local multi-user authentication (admin/researcher/viewer), HttpOnly session cookies, and login failure rate limiting. Do not expose it directly to the public internet; for remote access use an SSH tunnel or reverse proxy with HTTPS (`HISPLATFORM_AUTH_COOKIE_SECURE=true`). Backups exclude `.env` and credentials; logs may contain local paths, so review them before sharing.

## Related documents

- [Architecture (Chinese)](docs/architecture.md): components, data flows, 42-table 3NF schema, object-storage layout, auth/ops, known limitations.
- [Backup, restore and consistency inspection](docs/backup-restore.md): backup scripts, manifest validation, restore steps, consistency inspection, and `--fix` risks.
- [Model readiness matrix](docs/model-matrix.md): native/external smoke status, capabilities, and inference notes.
- [OpenAPI contract snapshot](docs/openapi.json): 81 paths, verified by `scripts/export_openapi.py --check`.
- [Group meeting report materials (Chinese)](docs/report/组会汇报.md): talk outline, screenshots, and five diagrams (architecture, data flow, swimlane, use case, technical roadmap).
- [Group meeting slides (Chinese)](docs/report/HISplatform-组会汇报.pptx): 32 slides, default template, Microsoft YaHei, three-line tables; one page per screen (20) with a screenshot and short feature notes.
- [Environment snapshot](environment.txt): conda environment, Python/Node/MinIO versions, key packages.
- [Work log 001: platform skeleton and backend core (Chinese)](日志/001-平台骨架与后端核心.md)
- [Work log 002: frontend and interaction (Chinese)](日志/002-前端与交互.md)
- [Work log 003: database 3NF refactor (Chinese)](日志/003-数据库3NF重构.md)
- [Chinese README](README.zh-CN.md)
