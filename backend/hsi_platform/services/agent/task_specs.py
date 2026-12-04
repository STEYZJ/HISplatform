from __future__ import annotations

import json
from typing import Any

from ...models import AgentTask

COMMON = """你是 HISplatform 的后台自动任务执行器，运行在仓库根目录。
平台用 ZCode + DeepSeek 调度你，任务完成后会把 result.json 写回平台。

规则：
1. 只处理本任务指定的对象，不要改动无关数据。
2. 不要直接改 SQLite；所有平台读写都通过：
   PYTHONPATH=backend python -m hsi_platform.cli <command> ...
3. 不要启动训练任务。
4. 不要输出、写入或提交任何 token、密钥、密码。
5. 最终必须在任务目录写 result.json：
   {"status":"succeeded|failed","summary":"...","changed":{...},"error":""}
"""


def _input(task: AgentTask) -> dict[str, Any]:
    try:
        data = json.loads(task.input_json or "{}")
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def build_spec(task: AgentTask) -> str:
    data = _input(task)
    header = f"# 任务 {task.id}: {task.title}\n\n类型: {task.kind}\n"
    if task.kind == "literature":
        ids = data.get("paper_ids") or ([data["paper_id"]] if data.get("paper_id") else [])
        body = f"""目标论文: {ids}

步骤：
1. 对每篇运行 `PYTHONPATH=backend python -m hsi_platform.cli papers context --id <id>`。
2. 若缺作者/期刊/年份/DOI/摘要，优先运行 `papers enrich --id <id>`（平台确定性补全）。
3. 对补全后仍有明显错误的标题/作者，使用 `papers apply --id <id> --fields '<json>'` 修正；只填空或明确错误的字段。
4. 最后运行一次 `papers context --id <id>` 确认。
5. 在 result.json 记录每篇论文的 changed 字段和仍缺失字段。
"""
    elif task.kind == "model_import":
        body = f"""模型包: {data.get('package_path', '')}
slug: {data.get('slug', '')}
目标 adapter: {data.get('adapter_path', '')}

步骤：
1. 阅读模型包入口、README、argparse 参数、输出格式和数据集加载逻辑。
2. 写出/修正 adapter YAML（entry、python_env、supported_datasets、dataset_flag、
   data_root_flag、seed_flag、output_flag、param_schema、result、artifacts）。
3. 运行 `PYTHONPATH=backend python -m hsi_platform.cli models doctor --slug <slug>`；
   若失败，修正 adapter 后重试一次。
4. 不要修改 vendor 源码，除非确实需要数据集 loader 兼容；改动要列在 result.json。
"""
    elif task.kind == "dataset_bridge":
        dataset_ids = data.get("dataset_ids") or ([data["dataset_id"]] if data.get("dataset_id") else [])
        model_id = data.get("model_id")
        lines = [
            f"- dataset#{dataset_id}" for dataset_id in dataset_ids
        ]
        body = f"""数据集:
{chr(10).join(lines)}
指定模型: {model_id or '全部外部模型'}

步骤：
1. 对每个数据集运行 `PYTHONPATH=backend python -m hsi_platform.cli datasets compatibility --id <id>`。
2. 对 state=needs_bridge/likely 且确实可桥接的模型，运行：
   `datasets bridge --dataset-id <id> --model-id <model_id> --alias <alias>`
3. 若通用桥接不足，不要伪造成功；在 result.json 写 needs_script: [{"dataset_id":..., "model_id":..., "reason":"..."}]。
4. 汇报已生成桥接的模型、alias、目录、警告和 needs_script。
"""
    elif task.kind == "dataset_script":
        body = f"""数据集: dataset#{data.get('dataset_id')}
模型: model#{data.get('model_id')}

步骤：
1. 阅读模型仓库的数据加载器、adapter 和 `datasets compatibility` 报告。
2. 只做最小兼容改动：优先改 adapters/ 下的 YAML；必要时在模型仓库内增加兼容加载逻辑。
3. 运行 `models doctor --slug <slug>` 验证；不要启动训练。
4. result.json 列出修改的文件、验证结果和仍需人工确认的点。
"""
    else:
        body = """平台分析任务：先运行 `overview`/`health`，再根据任务标题给出结论和可执行建议。"""
    return header + "\n" + COMMON + "\n" + body
