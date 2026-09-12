"""
Worker 运行时元数据自测：collect_runtime_metadata 的字段契约（A3）。
"""

from __future__ import annotations

import json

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
    "case_id",
    "case_version",
    "config_hash",
}


def _meta(**overrides) -> dict[str, str | None]:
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


def test_collect_runtime_metadata_field_contract():
    meta = _meta()
    assert set(meta) == _FIELDS
    assert meta["python_version"]
    assert meta["environment_type"] == "local"
    assert meta["model"] == "claude-sonnet-4-6"
    assert meta["case_id"] == "C06A"
    assert meta["case_version"] == "1"
    assert meta["config_hash"]


def test_collect_runtime_metadata_no_full_path_leak():
    """禁止把完整 PATH/环境变量带进 manifest 字段。"""
    meta = _meta()
    blob = json.dumps(meta, ensure_ascii=False)
    assert "PATH" not in blob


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


def test_worker_request_payload_trace_default_off():
    """payload_trace 缺省必须为 False（默认关闭控制产物体积），显式 True 才开启。"""
    req = WorkerRequest.from_dict({"turns": ["hi"], "workspace": "/tmp/ws"})
    assert req.payload_trace is False
    req_on = WorkerRequest.from_dict(
        {"turns": ["hi"], "workspace": "/tmp/ws", "payload_trace": True}
    )
    assert req_on.payload_trace is True
