"""
Worker 运行时元数据自测：collect_runtime_metadata 的字段契约（A3）。
"""

from __future__ import annotations

import json

from evals.kama_eval.schema import TrialLimits
from evals.kama_eval.worker import WorkerRequest, collect_runtime_metadata
from kama_claude.core.config import KamaConfig

_FIELDS = {
    "python_executable",
    "python_version",
    "platform",
    "environment_type",
    "git_available",
    "git_commit",
    "git_dirty",
    "model",
    "max_model_responses",
    "max_tokens_including_cache",
    "case_id",
    "case_version",
    "config_hash",
}


# 构造固定请求和配置，集中调用运行时元数据收集函数。
def _meta(**overrides) -> dict[str, str | int | bool | None]:
    req = WorkerRequest(
        turns=["hi"],
        workspace="/tmp/ws",
        case_id="C06A",
        case_version=1,
    )
    config = KamaConfig()
    config.llm.default_model = "claude-sonnet-4-6"
    config.agent.max_steps = 15
    return collect_runtime_metadata(req, config, **overrides)


# 功能：验证运行时元数据只输出约定字段并保留用例身份。
# 设计：精确比较字段集合，避免新增或遗漏字段悄然改变 manifest 契约。
def test_collect_runtime_metadata_field_contract():
    meta = _meta()
    assert set(meta) == _FIELDS
    assert meta["python_version"]
    assert meta["environment_type"] == "local"
    assert meta["model"] == "claude-sonnet-4-6"
    assert meta["max_model_responses"] is None
    assert meta["max_tokens_including_cache"] is None
    assert meta["case_id"] == "C06A"
    assert meta["case_version"] == "1"
    assert meta["config_hash"]


# 功能：验证运行时元数据不泄漏完整 PATH 或环境变量内容。
# 设计：序列化固定字段后检查敏感变量名，覆盖 manifest 落盘前的边界。
def test_collect_runtime_metadata_no_full_path_leak():
    """禁止把完整 PATH/环境变量带进 manifest 字段。"""
    meta = _meta()
    blob = json.dumps(meta, ensure_ascii=False)
    assert "PATH" not in blob


# 功能：验证影响 Agent 行为的基础配置变化会改变 config_hash。
# 设计：只改变 max_steps，保留模型和请求不变，断言哈希可用于复现比对。
def test_collect_runtime_metadata_hash_tracks_config_change():
    """config_hash 随 max_steps/model/whitelist 变化而变化（复现比对的依据）。"""
    req = WorkerRequest(turns=["hi"], workspace="/tmp/ws", case_id="X", case_version=1)
    c1 = KamaConfig()
    c1.llm.default_model = "m-a"
    c1.agent.max_steps = 10
    h1 = collect_runtime_metadata(req, c1)["config_hash"]
    c2 = KamaConfig()
    c2.llm.default_model = "m-a"
    c2.agent.max_steps = 20
    h2 = collect_runtime_metadata(req, c2)["config_hash"]
    assert h1 != h2


# 功能：验证默认与显式预算会原样进入运行时元数据。
# 设计：默认请求和显式 TrialLimits 分开构造，直接锁定 None 与整数的业务契约。
def test_collect_runtime_metadata_budget_values():
    default_meta = _meta()
    assert default_meta["max_model_responses"] is None
    assert default_meta["max_tokens_including_cache"] is None

    request = WorkerRequest(
        turns=["hi"],
        workspace="/tmp/ws",
        limits=TrialLimits(max_model_responses=7, max_tokens_including_cache=1234),
        case_id="BUDGET",
        case_version=1,
    )
    meta = collect_runtime_metadata(request, KamaConfig())
    assert meta["max_model_responses"] == 7
    assert meta["max_tokens_including_cache"] == 1234


# 功能：验证响应次数预算和 token 预算分别参与 config_hash 且同配置结果稳定。
# 设计：以无预算请求为基线，每次只改变一个 TrialLimits 字段，排除多字段联动干扰。
def test_collect_runtime_metadata_hash_tracks_budget_changes():
    config = KamaConfig()
    config.llm.default_model = "m-a"
    config.agent.max_steps = 10

    base_request = WorkerRequest(
        turns=["hi"],
        workspace="/tmp/ws",
        limits=TrialLimits(),
        case_id="BUDGET-HASH",
        case_version=1,
    )
    base_hash = collect_runtime_metadata(base_request, config)["config_hash"]
    assert collect_runtime_metadata(base_request, config)["config_hash"] == base_hash

    response_request = WorkerRequest(
        turns=["hi"],
        workspace="/tmp/ws",
        limits=TrialLimits(max_model_responses=7),
        case_id="BUDGET-HASH",
        case_version=1,
    )
    token_request = WorkerRequest(
        turns=["hi"],
        workspace="/tmp/ws",
        limits=TrialLimits(max_tokens_including_cache=1234),
        case_id="BUDGET-HASH",
        case_version=1,
    )
    response_hash = collect_runtime_metadata(response_request, config)["config_hash"]
    token_hash = collect_runtime_metadata(token_request, config)["config_hash"]
    assert response_hash != base_hash
    assert token_hash != base_hash
    assert response_hash != token_hash


# 功能：验证 payload_trace 默认关闭且显式开启时透传为 True。
# 设计：直接使用 WorkerRequest.from_dict，覆盖请求解码的默认值和显式开关。
def test_worker_request_payload_trace_default_off():
    """payload_trace 缺省必须为 False（默认关闭控制产物体积），显式 True 才开启。"""
    req = WorkerRequest.from_dict({"turns": ["hi"], "workspace": "/tmp/ws"})
    assert req.payload_trace is False
    req_on = WorkerRequest.from_dict(
        {"turns": ["hi"], "workspace": "/tmp/ws", "payload_trace": True}
    )
    assert req_on.payload_trace is True
