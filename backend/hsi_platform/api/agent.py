from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AgentTask, ModelRegistry, Paper
from ..services.agent import llm_gateway, personal_agent
from ..schemas import AgentAdaptRequest, AgentPaperEnrichRequest
from ..services.agent.agent_datasets import dataset_compatibility, prepare_bridge_for_adapter
from ..services.agent.agent_models import adapter_analysis
from ..services.agent.health import platform_health, platform_overview
from ..services.agent.literature import enrich_missing_papers, enrich_paper
from ..services.agent.llm_client import (
    LLMBudgetExceeded,
    LLMConfigError,
    LLMUpstreamError,
    billing_overview,
    test_connection,
    usage_summary,
)
from ..services.agent.llm_config import (
    config_payload,
    delete_config,
    get_config,
    upsert_config,
)
from ..services.agent.orca_runtime import get_orca_manager
from ..services.agent.task_queue import get_agent_task_worker
from ..services.agent.providers import (
    orca_binary,
    orca_state,
    workspace_path,
)
from ..services.agent.workflows import (
    WorkflowNotFound,
    dataset_workflow,
    model_workflow,
    paper_workflow,
    run_workflow,
)
from ..services.adapters import load_adapter, load_adapter_files
from ..services.auth import require_admin, require_agent_scope, require_user
from .orca_proxy import _proxied_pairing
from .serializers import model_summary, paper_summary

router = APIRouter(prefix="/api", tags=["agent"])


def _agent_user(user=Depends(require_user)):
    """Researcher/editor features (personal LLM config, workflows, chat)."""
    if getattr(user, "role", "") == "viewer":
        raise HTTPException(403, "只读用户不能使用智能体功能")
    return user


def _orca_user(user=Depends(require_admin)):
    """Shared Orca client can run terminals on the server: admin only."""
    return user


def _external_agent_user(user=Depends(require_agent_scope)):
    """External agents need a real account, agent scope, and editor access."""
    if getattr(user, "role", "") == "viewer":
        raise HTTPException(403, "只读用户不能使用外部 Agent 接入")
    return user


def _gateway_error(exc: Exception) -> JSONResponse:
    if isinstance(exc, LLMConfigError):
        status_code, error_type = 400, "invalid_request_error"
    elif isinstance(exc, LLMBudgetExceeded):
        status_code, error_type = 402, "insufficient_quota"
    elif isinstance(exc, LLMUpstreamError):
        status_code, error_type = 502, "upstream_error"
    else:
        status_code, error_type = 500, "gateway_error"
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "message": str(exc),
                "type": error_type,
                "code": error_type,
            }
        },
    )


def _task_payload(task: AgentTask) -> dict:
    def parse(value: str) -> object:
        try:
            return json.loads(value or "{}")
        except json.JSONDecodeError:
            return value

    return {
        "id": task.id,
        "kind": task.kind,
        "target_type": task.target_type,
        "target_id": task.target_id,
        "title": task.title,
        "status": task.status,
        "attempts": task.attempts or 0,
        "input": parse(task.input_json),
        "result": parse(task.result_json),
        "error": task.error,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
    }


@router.get("/agent/orca/status")
def agent_orca_status(user=Depends(_orca_user)):
    state = orca_state()
    return {
        **state,
        "workspace": state.get("workspace") or workspace_path(),
        "download": "https://orca.dev/download",
        "lifecycle": get_orca_manager().snapshot(),
    }


def _register_repo(binary: str) -> dict:
    workspace = workspace_path()
    try:
        result = subprocess.run(
            [binary, "repo", "add", "--path", workspace, "--kind", "git", "--json"],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except Exception as exc:
        raise HTTPException(400, f"Orca 接入失败: {exc}") from exc
    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        payload = {
            "stdout": (result.stdout or "")[-2000:],
            "stderr": (result.stderr or "")[-2000:],
        }
    state = orca_state(force=True)
    if result.returncode != 0 or not payload.get("ok"):
        raise HTTPException(400, f"Orca 接入失败: {payload}")
    return {"ok": True, "orca": state, "result": payload}


@router.get("/agent/orca/web")
def agent_orca_web(request: Request, user=Depends(_orca_user)):
    try:
        return _proxied_pairing(request)
    except ValueError as exc:
        # The Orca project can disappear when the repository moves or the
        # desktop app is reset. Re-register once, then retry the pairing.
        binary = orca_binary()
        if binary:
            try:
                _register_repo(binary)
                return _proxied_pairing(request)
            except Exception:
                pass
        raise HTTPException(409, str(exc)) from exc


@router.post("/agent/orca/setup")
def agent_orca_setup(user=Depends(_orca_user)):
    binary = orca_binary()
    if not binary:
        raise HTTPException(400, "未找到 Orca；请先从 https://orca.dev/download 安装")
    state = orca_state()
    if state.get("ready"):
        return {"ok": True, "orca": state, "already_registered": True}
    return _register_repo(binary)


@router.post("/agent/orca/start")
def agent_orca_start(user=Depends(_orca_user)):
    if not orca_binary():
        raise HTTPException(400, "未找到 Orca；请先从 https://orca.dev/download 安装")
    snapshot = get_orca_manager().start()
    return {"ok": snapshot.get("phase") not in {"failed", "off"}, "lifecycle": snapshot}


@router.post("/agent/orca/stop")
def agent_orca_stop(user=Depends(_orca_user)):
    manager = get_orca_manager()
    snapshot = manager.snapshot()
    if not snapshot.get("owned"):
        raise HTTPException(409, "Orca 不是平台启动的实例，不能由平台停止")
    result = manager.stop()
    return {"ok": True, **result, "lifecycle": manager.snapshot()}


@router.get("/agent/overview")
def agent_overview(session: Session = Depends(get_db)):
    return platform_overview(session)


@router.get("/agent/health")
def agent_health(session: Session = Depends(get_db)):
    return platform_health(session)


@router.post("/agent/tasks/{task_id}/retry")
def retry_agent_task(
    task_id: int,
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    task = session.get(AgentTask, task_id)
    if task is None:
        raise HTTPException(404, "任务不存在")
    role = getattr(user, "role", "")
    user_id = getattr(user, "id", None)
    if role != "admin":
        # Only the creator (or an admin) may retry a task; retrying spends the
        # original creator's personal LLM budget and runs with their config.
        if user_id is None or task.created_by is None or task.created_by != user_id:
            raise HTTPException(403, "只能重试自己创建的任务")
    if task.status in {"queued", "running"}:
        raise HTTPException(409, "任务已在队列/运行中")
    task.status = "queued"
    task.error = ""
    task.result_json = "{}"
    task.claimed_at = None
    task.started_at = None
    task.finished_at = None
    session.commit()
    get_agent_task_worker().wake()
    return {"ok": True}


@router.get("/agent/tasks")
def list_agent_tasks(
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    statement = select(AgentTask).order_by(AgentTask.id.desc()).limit(limit)
    user_id = getattr(user, "id", None)
    if user_id is not None:
        statement = statement.where(AgentTask.created_by.in_([user_id, None]))
    return {"items": [_task_payload(item) for item in session.scalars(statement).all()]}


def _record_task(
    session: Session,
    user,
    *,
    kind: str,
    title: str,
    target_type: str = "",
    target_id: int | None = None,
    input_payload: dict | None = None,
    result: dict | None = None,
    error: str = "",
) -> AgentTask:
    task = AgentTask(
        kind=kind,
        title=title[:256],
        target_type=target_type,
        target_id=target_id,
        status="failed" if error else "succeeded",
        input_json=json.dumps(input_payload or {}, ensure_ascii=False, default=str),
        result_json=json.dumps(result or {}, ensure_ascii=False, default=str),
        error=error[:2000],
        created_by=getattr(user, "id", None),
    )
    session.add(task)
    session.commit()
    return task


@router.post("/agent/adapt/literature")
def adapt_literature(
    payload: AgentPaperEnrichRequest,
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    if not payload.all_missing:
        raise HTTPException(400, "请提供 paper_id 或 all_missing=true")
    result = enrich_missing_papers(
        session,
        limit=payload.limit,
        online=payload.online,
    )
    task = _record_task(
        session,
        user,
        kind="literature",
        title=f"批量补全文献元数据（{result['changed']}/{result['checked']}）",
        target_type="paper",
        input_payload=payload.model_dump(),
        result=result,
    )
    return {"task": _task_payload(task), **result}


@router.post("/agent/adapt/paper/{paper_id}")
def adapt_one_paper(
    paper_id: int,
    online: bool = Query(default=True),
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    paper = session.get(Paper, paper_id)
    if paper is None:
        raise HTTPException(404, "论文不存在")
    try:
        result = enrich_paper(session, paper, online=online)
        session.commit()
        task = _record_task(
            session,
            user,
            kind="literature",
            title=f"补全文献: {paper.title[:80]}",
            target_type="paper",
            target_id=paper.id,
            input_payload={"online": online},
            result=result,
        )
        return {
            "task": _task_payload(task),
            "result": result,
            "paper": paper_summary(session, paper),
        }
    except Exception as exc:
        session.rollback()
        _record_task(
            session,
            user,
            kind="literature",
            title=f"补全文献失败: {paper.title[:80]}",
            target_type="paper",
            target_id=paper.id,
            error=str(exc),
        )
        raise HTTPException(400, str(exc)) from exc


@router.post("/agent/adapt/dataset")
def adapt_dataset(
    payload: AgentAdaptRequest,
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    if payload.target_id is None:
        raise HTTPException(400, "缺少 dataset_id")
    try:
        if payload.model_id is not None:
            result = prepare_bridge_for_adapter(
                session,
                payload.target_id,
                model_id=payload.model_id,
                alias=payload.alias,
            )
            title = f"生成数据集桥接: dataset#{payload.target_id} → model#{payload.model_id}"
        else:
            from ..models import Dataset

            dataset = session.get(Dataset, payload.target_id)
            if dataset is None:
                raise ValueError("数据集不存在")
            result = dataset_compatibility(session, dataset)
            title = f"数据集兼容性分析: {dataset.name}"
        task = _record_task(
            session,
            user,
            kind="dataset",
            title=title,
            target_type="dataset",
            target_id=payload.target_id,
            input_payload=payload.model_dump(),
            result=result,
        )
        return {"task": _task_payload(task), "result": result}
    except Exception as exc:
        session.rollback()
        _record_task(
            session,
            user,
            kind="dataset",
            title=f"数据集适配失败: dataset#{payload.target_id}",
            target_type="dataset",
            target_id=payload.target_id,
            input_payload=payload.model_dump(),
            error=str(exc),
        )
        raise HTTPException(400, str(exc)) from exc


@router.post("/agent/adapt/model")
def adapt_model(
    payload: AgentAdaptRequest,
    session: Session = Depends(get_db),
    user=Depends(require_user),
):
    if payload.target_id is None:
        raise HTTPException(400, "缺少 model_id")
    model = session.get(ModelRegistry, payload.target_id)
    if model is None or model.deleted_at is not None:
        raise HTTPException(404, "模型不存在")
    spec = None
    if model.adapter_file:
        specs = load_adapter_files(Path(model.adapter_file).parent)
        spec = next((item for item in specs if item.slug == model.slug), None)
    if spec is None:
        spec = load_adapter(model.slug)
    analysis = adapter_analysis(spec) if spec else None
    result = {
        "model": model_summary(session, model),
        "adapter": analysis,
        "recommendation": (
            "适配器完整"
            if analysis and not analysis["warnings"]
            else "适配器存在缺口；先补 result/artifacts 规则，或让 Orca 根据仓库输出格式修改 adapter.yaml"
        ),
    }
    task = _record_task(
        session,
        user,
        kind="model",
        title=f"模型适配诊断: {model.name}",
        target_type="model",
        target_id=model.id,
        input_payload=payload.model_dump(),
        result=result,
    )
    return {"task": _task_payload(task), "result": result}

def _llm_user_id(user) -> int:
    user_id = getattr(user, "id", None)
    if user_id is None:
        raise HTTPException(400, "请启用多用户认证账号以配置个人 API")
    return int(user_id)


def _llm_http_exception(exc: Exception) -> HTTPException:
    if isinstance(exc, WorkflowNotFound):
        return HTTPException(404, exc.detail)
    if isinstance(exc, LLMConfigError):
        return HTTPException(400, str(exc))
    if isinstance(exc, LLMBudgetExceeded):
        return HTTPException(402, str(exc))
    if isinstance(exc, LLMUpstreamError):
        return HTTPException(502, str(exc))
    return HTTPException(500, "智能体服务内部错误")


@router.get("/agent/llm/config")
def get_llm_config(
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    return config_payload(get_config(session, user_id), include_providers=True)


@router.put("/agent/llm/config")
def put_llm_config(
    payload: dict,
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    try:
        config = upsert_config(session, user_id, payload)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(400, str(exc)) from exc
    return config_payload(config, include_providers=True)


@router.delete("/agent/llm/config")
def remove_llm_config(
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    delete_config(session, user_id)
    return {"ok": True}


@router.post("/agent/llm/config/test")
def test_llm_config(
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    try:
        return test_connection(session, user_id)
    except (LLMConfigError, LLMBudgetExceeded, LLMUpstreamError) as exc:
        raise _llm_http_exception(exc) from exc


@router.get("/agent/llm/usage")
def get_llm_usage(
    month: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    try:
        return usage_summary(
            session,
            user_id,
            month=month,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/agent/llm/billing")
def get_llm_billing(
    month: str | None = Query(default=None),
    session: Session = Depends(get_db),
    user=Depends(require_admin),
):
    _llm_user_id(user)
    try:
        return billing_overview(session, month=month)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _workflow_response(outcome: dict) -> dict:
    return {
        "task": _task_payload(outcome["task"]),
        "result": outcome["result"],
        "applied": outcome["applied"],
        "usage": outcome["usage"],
    }


@router.post("/agent/workflows/paper/{paper_id}")
def agent_workflow_paper(
    paper_id: int,
    apply: bool = Query(default=True),
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    try:
        outcome = paper_workflow(session, user_id, paper_id, apply=apply)
    except (WorkflowNotFound, LLMConfigError, LLMBudgetExceeded, LLMUpstreamError) as exc:
        raise _llm_http_exception(exc) from exc
    return _workflow_response(outcome)


@router.post("/agent/workflows/dataset/{dataset_id}")
def agent_workflow_dataset(
    dataset_id: int,
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    try:
        outcome = dataset_workflow(session, user_id, dataset_id)
    except (WorkflowNotFound, LLMConfigError, LLMBudgetExceeded, LLMUpstreamError) as exc:
        raise _llm_http_exception(exc) from exc
    return _workflow_response(outcome)


@router.post("/agent/workflows/model/{model_id}")
def agent_workflow_model(
    model_id: int,
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    try:
        outcome = model_workflow(session, user_id, model_id)
    except (WorkflowNotFound, LLMConfigError, LLMBudgetExceeded, LLMUpstreamError) as exc:
        raise _llm_http_exception(exc) from exc
    return _workflow_response(outcome)


@router.post("/agent/workflows/run/{run_id}")
def agent_workflow_run(
    run_id: int,
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    try:
        outcome = run_workflow(session, user_id, run_id)
    except (WorkflowNotFound, LLMConfigError, LLMBudgetExceeded, LLMUpstreamError) as exc:
        raise _llm_http_exception(exc) from exc
    return _workflow_response(outcome)


def _chat_http_exception(exc: Exception) -> HTTPException:
    if isinstance(exc, personal_agent.AgentChatNotFound):
        return HTTPException(404, str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(400, str(exc))
    return _llm_http_exception(exc)


@router.get("/agent/chat/sessions")
def agent_chat_list_sessions(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    return personal_agent.list_chat_sessions(
        session, user_id, limit=limit, offset=offset
    )


@router.post("/agent/chat/sessions")
def agent_chat_create_session(
    payload: dict | None = Body(default=None),
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    data = payload if isinstance(payload, dict) else {}
    title = data.get("title", "")
    if title is not None and not isinstance(title, str):
        raise HTTPException(400, "会话标题必须为文本")
    try:
        return personal_agent.create_chat_session(
            session, user_id, title or ""
        )
    except Exception as exc:
        raise _chat_http_exception(exc) from exc


@router.delete("/agent/chat/sessions/{session_id}")
def agent_chat_delete_session(
    session_id: int,
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    try:
        personal_agent.delete_chat_session(session, user_id, session_id)
    except Exception as exc:
        raise _chat_http_exception(exc) from exc
    return {"ok": True}


@router.get("/agent/chat/sessions/{session_id}/messages")
def agent_chat_get_messages(
    session_id: int,
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    try:
        return personal_agent.get_chat_messages(session, user_id, session_id)
    except Exception as exc:
        raise _chat_http_exception(exc) from exc


@router.post("/agent/chat/sessions/{session_id}/messages")
def agent_chat_send_message(
    session_id: int,
    payload: dict | None = Body(default=None),
    session: Session = Depends(get_db),
    user=Depends(_agent_user),
):
    user_id = _llm_user_id(user)
    data = payload if isinstance(payload, dict) else {}
    content = data.get("content")
    if not isinstance(content, str):
        raise HTTPException(400, "消息内容必须为文本")
    try:
        return personal_agent.send_chat_message(
            session, user_id, session_id, content
        )
    except Exception as exc:
        raise _chat_http_exception(exc) from exc


# ---------------------------------------------------------------- external agent


@router.get("/agent/external/config")
def get_external_agent_config(
    session: Session = Depends(get_db),
    user=Depends(_external_agent_user),
):
    """Return connection details for user-installed agents (no secrets)."""
    user_id = _llm_user_id(user)
    config = get_config(session, user_id)
    payload = config_payload(config, include_providers=False)
    api_style = str(payload.get("api_style") or "openai")
    configured = bool(payload.get("configured"))
    enabled = bool(payload.get("enabled", True))
    supported = bool(configured and enabled and api_style == "openai")
    if not configured:
        reason = "尚未配置个人 LLM API"
    elif not enabled:
        reason = "个人 LLM API 配置已停用"
    elif api_style != "openai":
        reason = f"当前服务商（{payload.get('provider_label') or payload.get('provider')}）不是 OpenAI 兼容接口，模型网关不可用；可让 Agent 使用自己的 API 账号并只接入平台 MCP 工具"
    else:
        reason = ""
    return {
        "configured": configured,
        "enabled": enabled,
        "provider": payload.get("provider", ""),
        "provider_label": payload.get("provider_label", ""),
        "model": payload.get("model", ""),
        "api_style": api_style,
        "gateway": {
            "supported": supported,
            "reason": reason,
            "base_url_path": "/api/agent/gateway/v1",
            "models_path": "/api/agent/gateway/v1/models",
            "chat_completions_path": "/api/agent/gateway/v1/chat/completions",
        },
        "mcp": {
            "endpoint_path": "/api/mcp",
            "transport": "streamable-http",
            "stdio_bridge": "sdk/hsi_mcp.py",
        },
        "required_token_scopes": ["read", "write", "agent"],
    }


@router.get("/agent/gateway/v1/models")
def external_agent_models(
    session: Session = Depends(get_db),
    user=Depends(_external_agent_user),
):
    try:
        data = llm_gateway.models_payload(session, _llm_user_id(user))
    except Exception as exc:
        if isinstance(exc, LLMConfigError):
            return _gateway_error(exc)
        raise
    return JSONResponse(data)


@router.post("/agent/gateway/v1/chat/completions")
def external_agent_chat_completions(
    background_tasks: BackgroundTasks,
    payload: dict = Body(...),
    session: Session = Depends(get_db),
    user=Depends(_external_agent_user),
):
    user_id = _llm_user_id(user)
    stream_flag = payload.get("stream", False)
    if not isinstance(stream_flag, bool):
        return _gateway_error(
            llm_gateway.GatewayRequestError("stream 必须是布尔值")
        )
    if stream_flag:
        try:
            stream = llm_gateway.open_gateway_stream(session, user_id, payload)
        except Exception as exc:
            if isinstance(
                exc, (LLMConfigError, LLMBudgetExceeded, LLMUpstreamError)
            ):
                return _gateway_error(exc)
            raise
        background_tasks.add_task(stream.close)
        return StreamingResponse(
            stream.iter_bytes(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
            background=background_tasks,
        )
    try:
        data = llm_gateway.complete_gateway_chat(session, user_id, payload)
    except Exception as exc:
        if isinstance(exc, (LLMConfigError, LLMBudgetExceeded, LLMUpstreamError)):
            return _gateway_error(exc)
        raise
    return JSONResponse(data)
