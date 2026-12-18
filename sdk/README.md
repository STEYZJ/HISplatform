# HISplatform Python SDK / CLI

轻量客户端，只依赖标准库与 `httpx`。适用于脚本批量提交实验、下载基准导出、导出/导入实验包等场景。

## 1. 创建个人 API Token

Token 只在创建时返回一次明文（格式 `hsi_pat_...`），平台仅保存 SHA-256 摘要与 `token_prefix`，之后无法再次查看明文。

- 页面方式：登录平台 → 账户设置 → 个人 API Token → 新建，复制保存返回的 Token。
- 命令行方式（使用登录后的 Cookie 或已有 Token）：

```bash
curl -s -X POST http://127.0.0.1:8010/api/auth/tokens \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $HISPLATFORM_TOKEN" \
  -d '{"name":"my-cli","expires_days":90}'
```

首次可使用用户名密码登录并保存 Cookie：

```bash
curl -s -c cookie.txt -X POST http://127.0.0.1:8010/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"你的密码"}'
curl -s -b cookie.txt -X POST http://127.0.0.1:8010/api/auth/tokens \
  -H "Content-Type: application/json" \
  -d '{"name":"my-cli","expires_days":90}'
```

Token 支持 `Authorization: Bearer hsi_pat_...` 访问所有受保护 API；viewer 角色的 Token 仍受只读限制（写接口返回 403）。可在 `GET /api/auth/tokens` 查看前缀/最近使用时间，通过 `DELETE /api/auth/tokens/{id}` 撤销。

## 2. CLI 用法

```bash
# 基础配置：--token 或环境变量 HISPLATFORM_TOKEN / API_TOKEN
export HISPLATFORM_TOKEN="hsi_pat_..."
export HISPLATFORM_BASE_URL="http://127.0.0.1:8010"   # 可选

python sdk/hsi_client.py health
python sdk/hsi_client.py runs list --status completed --limit 20
python sdk/hsi_client.py runs get 12
python sdk/hsi_client.py runs wait 12 --timeout 3600 --poll 5
python sdk/hsi_client.py datasets upload --name "Toy" --slug toy --files data/dataset/Toy/toy_cube.mat data/dataset/Toy/toy_gt.mat
python sdk/hsi_client.py benchmarks --format csv --output benchmark.csv
python sdk/hsi_client.py benchmarks --metric kappa --dataset-slug toy
python sdk/hsi_client.py bundle download 12 --output run-12-bundle.zip
python sdk/hsi_client.py bundle import run-12-bundle.zip
```

通用参数：`--base-url`（默认 `http://127.0.0.1:8010`）、`--token`、`--http-timeout`（默认 30 秒）。输出为 JSON（便于 `jq` 等脚本处理）；benchmarks 指定 `--format` 且未指定 `--output` 时输出导出的文本内容。CLI 错误以 JSON 写入 stderr 并返回非零退出码。

## 3. Python 示例

```python
from sdk.hsi_client import HSIClient, HSIClientError

with HSIClient(base_url="http://127.0.0.1:8010", token="hsi_pat_xxx") as client:
    print(client.health())
    models = client.list_models()
    datasets = client.list_datasets()
    runs = client.list_runs({"status": "completed", "limit": 10})

    dataset = client.upload_dataset("Toy", ["data/dataset/Toy/toy_cube.mat", "data/dataset/Toy/toy_gt.mat"])

    # 提交实验（字段与 POST /api/runs 一致）
    run = client.create_run(
        dataset_version_id=1,
        split_id=1,
        model_id=1,
        params={"epochs": 5, "lr": 0.01},
        seed=42,
        device="cpu",
    )
    finished = client.wait_run(run.get("id"), timeout=3600, poll=5)

    # Sweep 参数组合
    client.submit_sweep(
        model_id=1,
        dataset_version_id=1,
        split_id=1,
        sweep={"lr": [0.01, 0.001]},
    )

    # 基准导出与实验包
    client.download_benchmark_export("csv", {"metric": "oa"}, dest="benchmark.csv")
    client.download_run_bundle(1, "run-1-bundle.zip", include_checkpoints=True)
    client.import_run_bundle("run-1-bundle.zip")
```

也可以直接用环境变量初始化：`HSIClient()` 会读取 `HISPLATFORM_TOKEN`（或 `API_TOKEN`）与 `HISPLATFORM_BASE_URL`。

## 4. 错误码与超时

- `HSIClientError` 包含 `message`、`status_code`、`detail` 三个属性。
  - HTTP 4xx/5xx：`status_code` 为响应状态码，`detail` 为服务端 `detail` 字段（如 401 未登录/Token 失效、403 权限不足、404 不存在、422 参数校验失败）。
  - 网络连接失败：`status_code=None`，`message` 说明请求失败原因。
  - `wait_run` 超时：`status_code=None`，`detail` 包含最后状态；可增大 `timeout` 或稍后重试。
- 单次请求默认超时 30 秒，可通过 `HSIClient(timeout=...)` 或 CLI `--http-timeout` 调整；`wait_run` 的 `timeout` 是整体等待上限，`poll` 是轮询间隔。
- 服务端密码/SMTP 凭据/Token 明文不会回显或写入日志；请通过环境变量或本机受限文件保存 Token，不要把 Token 提交到仓库。
