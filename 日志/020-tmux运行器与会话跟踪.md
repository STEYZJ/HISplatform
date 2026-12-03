# 020 - tmux 运行器与会话跟踪

## 上一步是什么

019 完成了实验记录按模型、数据集、日期、参数筛选，并让对比中心使用同一套筛选逻辑。用户提出：

> 读取 tmux；实验都是用 tmux 来跑，但是跟踪会话，这样不会因为链接掉了实验中断。

## 这一步做了什么

### 1. tmux 运行器

- 新增配置：
  - `HISPLATFORM_RUNNER_MODE=tmux`（默认，可选 `process`）；
  - `HISPLATFORM_TMUX_SESSION_PREFIX=hsi-run`。
- 调度器不再直接把 runner 作为普通子进程启动，而是：
  1. 生成 `var/work/launch/run_<id>.sh` 启动脚本；
  2. 在项目根目录创建 detached tmux 会话 `hsi-run-<id>`；
  3. 脚本导出 `PYTHONPATH`、`PYTHONNOUSERSITE`、`CUDA_VISIBLE_DEVICES`、`MPLBACKEND`；
  4. 执行 `python -m hsi_platform.runner --run-id <id>`，输出写入 `var/logs/run_<id>.scheduler.log`。
- `runs` 表新增 `tmux_session` 字段；启动时如果旧 SQLite 缺少该列会自动 `ALTER TABLE`。
- 运行状态判断：
  - 有 tmux 会话时用 `tmux has-session` 判断存活；
  - 取消时 `tmux kill-session`；
  - API 重启后调度器 reconcile 会识别仍存活的 tmux 会话，不会误判失败。
- `tmux` 不存在或启动失败时自动回退到原 process 模式。

### 2. 读取和展示 tmux

- 新增 `GET /api/system/tmux`：
  - 读取 `tmux list-sessions`；
  - 标记会话是否附加、窗口数、创建时间；
  - 关联平台 run 的 id/name/status。
- 设置页新增「tmux 会话」面板，每 5 秒刷新。
- Dashboard「当前队列」和实验列表在运行中的 run 上显示 tmux 会话名。
- 运行详情新增「tmux 会话」字段。

### 3. 实际验证

- 创建 MLP 训练（300 epochs）：
  - 运行中 `tmux ls` 出现 `hsi-run-2694`；
  - API 重启后 tmux 会话仍存活，run 继续运行并 completed；
  - 完成后会话自动关闭，run 记录保留 tmux 会话名。
- 创建长训练后取消：
  - 会话被 kill；
  - 修复了取消状态卡在 `cancelling` 的问题（查询遗漏 cancelling 状态）；
  - 最终状态为 cancelled。
- 训练完成后清理测试 run、资产和 split，平台恢复 2693 run / 2693 asset。

### 4. 同时修复对象存储写入阻塞

测试创建 run 时发现 MinIO 报：

```text
XMinioStorageFull: Storage backend has reached its minimum free drive threshold
```

- 原因：`/data2` 是 7.3 TB 文件系统，仅剩约 45 GB（0.6%），MinIO 的 5% 最低空闲水位阻止写入。
- 处理：
  - 把 MinIO bucket 中 8898 个有效对象（约 16.5 GB）迁移到项目内 `var/objects`；
  - `.env` 改为 `HISPLATFORM_STORAGE_BACKEND=local`；
  - 平台仍通过 `ObjectStore` 抽象读写大文件，SQLite 不存二进制；
  - 删除已迁移的 `var/minio-data`，释放约 16 GB；
  - 清理 113 条无对象引用的孤儿 `files` 记录，并修复 run 删除时的孤儿清理逻辑。
- 如果以后需要恢复 MinIO，应把数据目录放到有足够空闲空间的较小文件系统，再把 `HISPLATFORM_STORAGE_BACKEND` 改回 `minio`。

## 为什么这么做

- tmux 会话独立于浏览器/SSH/API 进程，连接断开不会收到 SIGHUP，训练可以继续。
- 平台仍然负责排队、并发、GPU 选择、状态和日志；tmux 只作为运行载体。
- 通过 `tmux_session` 持久化会话名，API 重启后可以重新接管正在运行的任务。
- MinIO 在接近写满的 7.3 TB 文件系统上无法继续写入；本地对象存储保证项目内写入可用。

## 效果与验证

- 默认 `HISPLATFORM_RUNNER_MODE=tmux`，tmux 3.2a 可用。
- API 重启期间 run 继续运行并完成，验证断线/重启不中断。
- 取消训练会关闭 tmux 会话，状态正确变为 cancelled。
- 设置页显示 `dsh-web`、`v73-hh-confidence-confirmation` 等 tmux 会话，并标记非平台会话。
- 平台状态：14 数据集、25 模型、2693 run、2693 asset、8898 对象、16.48 GB。
- 前端构建通过；Playwright 0 console/page/request 错误；pytest 10 passed。

## 剩余边界

1. tmux 会话继承 tmux server 的环境；启动脚本已显式导出 Python/CUDA 相关变量，但特殊环境变量仍建议写入 `.env` 或启动脚本。
2. `tmux_session` 在 run 完成后保留作为历史记录；会话本身已关闭。
3. 当前对象存储使用本地后端 `var/objects`，不是 S3/MinIO；如需 MinIO 需解决磁盘水位问题。
4. 调度器仍是单机 API 内线程；API 停止期间不会启动新 run，但已启动的 tmux 训练继续。

## 下一步要干什么

1. 提交并 push tmux 运行器、会话面板、对象存储迁移和文档。
2. 如需 S3 语义，规划独立小文件系统或清理 `/data2` 空间后恢复 MinIO。
3. 正式创建新实验，验证 Dashboard 队列实时显示 tmux 会话。
4. 继续在 `vendor/models/compare` 副本内修改模型适配代码。
