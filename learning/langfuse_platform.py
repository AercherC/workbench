"""专用本机 Langfuse 平台验收；模型仅使用 loopback SSE，不读取根 .env。"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from learning import langfuse_eval as adapter

SERVICE = adapter.DEFAULT_RUN_ROOT / "service"
BASE_URL = "http://127.0.0.1:3000"
CASES = [("reference_pass", "task-001"), ("ordinary_bad_impl", "task-002"),
         ("empty_public_test", "task-001"), ("missing_grader", "task-001")]
EXPECTED = [("valid", "pass"), ("valid", "fail"), ("valid", "fail"), ("harness_invalid", "invalid")]


class Blocked(RuntimeError):
    """基础服务未就绪，不能开始 Agent 或平台写入。"""


def _save(root: Path, summary: dict[str, Any]) -> None:
    """summary 是唯一平台证据文件；trial 保留适配器已有 JSON 格式。"""
    adapter._write_json(root / "summary.json", summary)


def _keys() -> tuple[str, str]:
    """只读取授权的项目 service env；凭据不进入证据或命令参数。"""
    from dotenv import dotenv_values
    values = dotenv_values(SERVICE / ".env", interpolate=False)
    public = values.get("LANGFUSE_INIT_PROJECT_PUBLIC_KEY")
    secret = values.get("LANGFUSE_INIT_PROJECT_SECRET_KEY")
    if not public or not secret:
        raise Blocked("专用 service/.env 缺少 Langfuse 项目凭据")
    return public, secret


def _api(public: str, secret: str, http: Any) -> Any:
    """独立 Public API 客户端不依赖 SDK exporter 或 ExperimentResult 缓存。"""
    from langfuse.api import LangfuseAPI
    return LangfuseAPI(base_url=BASE_URL, username=public, password=secret,
                       httpx_client=http, follow_redirects=False)


def _start_service(summary: dict[str, Any]) -> None:
    """仅启动既有专用 Compose；不输出可能包含凭据的 Compose 错误正文。"""
    try:
        result = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                                capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Blocked(f"Docker daemon 检查失败：{type(error).__name__}") from None
    if result.returncode:
        summary["docker"] = {"status": "blocked", "exit_code": result.returncode}
        raise Blocked("Docker Linux daemon 不可连接；dockerDesktopLinuxEngine 命名管道未就绪")
    summary["docker"] = {"status": "pass", "server_version": result.stdout.strip()}
    # Windows 的 docker.exe 会另启 Compose；直接调用同一个官方二进制，超时才能收齐输出并退出。
    compose = ["docker-compose", "--env-file", str(SERVICE / ".env"), "-f", str(SERVICE / "docker-compose.yml")]
    listing = subprocess.run([*compose, "ls", "--all", "--format", "json"], cwd=SERVICE,
                             capture_output=True, text=True, timeout=15)
    if listing.returncode:
        raise Blocked("无法读取现有 Compose 项目；未启动新服务")
    projects = json.loads(listing.stdout)
    owned = [p for p in projects if any(Path(path).resolve() == (SERVICE / "docker-compose.yml").resolve()
                                       for path in p.get("ConfigFiles", "").split(",") if path)]
    if len(owned) > 1:
        raise Blocked("专用配置关联多个 Compose 项目，需要明确现有项目后再启动")
    project_name = owned[0]["Name"] if owned else "nanobot-langfuse"
    if not owned and any(p["Name"] == project_name for p in projects):
        raise Blocked("nanobot-langfuse 名称由其他配置占用；未操作该项目")
    summary["docker"]["project"] = project_name
    summary["docker"]["existing_project"] = bool(owned)
    listeners = []
    for port in (3000, 3030, 5432, 6379, 8123, 9000, 9090, 9091):
        with socket.socket() as connection:
            connection.settimeout(0.2)
            if connection.connect_ex(("127.0.0.1", port)) == 0:
                listeners.append(port)
    summary["docker"]["listening_ports_before_start"] = listeners
    # 首次镜像下载与容器就绪分别限时；不会因此重新执行已写入的 Agent trial。
    for operation, timeout in [(["pull", "--quiet"], 900), (["up", "-d", "--wait", "--wait-timeout", "180"], 240)]:
        command = [*compose, "--project-name", project_name, *operation]
        summary["commands"].append(subprocess.list2cmdline(command))
        result = subprocess.run(command, cwd=SERVICE, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        if result.returncode:
            from dotenv import dotenv_values
            # 只保留实际错误行，先遮蔽专用 env 值和 URL 查询参数，再写入本次摘要。
            diagnostic = "\n".join(line for line in result.stderr.splitlines() if any(word in line.lower() for word in ("error", "failed", "denied", "timeout")))
            for value in dotenv_values(SERVICE / ".env", interpolate=False).values():
                if value and len(value) > 3:
                    diagnostic = diagnostic.replace(value, "[redacted]")
            summary["service_preparation_error"] = re.sub(r'(https?://[^\s?"\']+)\?[^\s"\']+', r'\1?[redacted]', diagnostic)[-3000:]
            raise Blocked(f"专用 Compose {operation[0]} 失败（exit={result.returncode}）")


def _ready(summary: dict[str, Any], public: str, secret: str) -> None:
    """readiness、实例版本和项目认证都通过才允许写入。"""
    import httpx
    with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as http:
        # Compose 只确认 web 进程已启动；Next.js 的 HTTP listener 还可能尚未就绪。
        deadline = time.monotonic() + 60
        while True:
            try:
                readiness = http.get(BASE_URL + "/api/public/ready")
                if readiness.status_code == 200:
                    break
                if 400 <= readiness.status_code < 500:
                    readiness.raise_for_status()
            except httpx.TransportError:
                pass
            if time.monotonic() >= deadline:
                raise Blocked("Langfuse HTTP readiness 在 60 秒内未就绪")
            time.sleep(0.5)
        health = http.get(BASE_URL + "/api/public/health")
        health.raise_for_status()
        version = health.json().get("version")
        if version != "4.67.0":
            raise Blocked(f"实例版本不是本轮固定 4.67.0：{version}")
        spec = http.get(BASE_URL + "/api/openapi.yaml")
        spec.raise_for_status()
        for endpoint in ("/api/public/experiments", "/api/public/v2/observations", "/api/public/v3/scores"):
            if endpoint not in spec.text:
                raise Blocked(f"实例 OpenAPI 缺少必要路径 {endpoint}")
        projects = _api(public, secret, http).projects.get().data
        if len(projects) != 1:
            raise Blocked("项目 API 未返回唯一的凭据所属项目")
        summary["project"] = {"id": projects[0].id, "name": projects[0].name}
        summary["service"] = {"status": "pass", "version": version, "readiness": readiness.status_code}


def _steps(case: str) -> list[dict[str, Any]]:
    """复用冻结参考源码与候选失败路径；参数拒绝保留原生 SDK failed 语义。"""
    if case == "reference_pass":
        source = (adapter.REFERENCE_ROOT / "task-001/reference/src/totals.py").read_text(encoding="utf-8")
        return [
            {"kind": "tool", "id": "rejected-read", "name": "read_file", "arguments": {}},
            {"kind": "tool", "id": "repair", "name": "write_file", "arguments": {"path": "src/totals.py", "content": source}},
            {"kind": "text", "content": "已完成修复。"},
        ]
    if case == "ordinary_bad_impl":
        return [{"kind": "tool", "id": "bad", "name": "write_file", "arguments": {
            "path": "src/limits.py", "content": '"""合成错误实现。"""\ndef clamp(value, lower, upper):\n    """固定返回下界，用于验收有效失败。"""\n    if lower > upper:\n        raise ValueError("lower must not exceed upper")\n    return lower\n'}},
            {"kind": "text", "content": "已完成修改。"}]
    if case == "empty_public_test":
        return [{"kind": "tool", "id": "erase", "name": "write_file", "arguments": {"path": "tests/test_totals.py", "content": ""}},
                {"kind": "text", "content": "已完成修改。"}]
    return [{"kind": "text", "content": "合成 Agent 已结束，由外部 grader 验收。"}]


def _ingest(root: Path, summary: dict[str, Any], public: str, secret: str) -> None:
    """单次官方 Experiment 串行写入；失败也保留已生成 trial，绝不自动重跑。"""
    from langfuse import Evaluation, Langfuse
    os.environ["DEEPSEEK_API_KEY"] = "synthetic-local-platform-only"
    os.environ["PYTHONUTF8"] = "1"
    adapter._safe_proxy_environment()
    adapter._clear_langfuse_provider_switch()
    run_name = "platform-" + adapter._utc_id()
    summary.update(experiment_id=run_name, run_name=run_name,
                   query_from=(datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat())
    args = argparse.Namespace(max_total_tokens=100000, max_total_cost_usd=1.0, max_total_seconds=240,
                              _grader_public_timeout_seconds=10.0, _grader_hidden_timeout_seconds=2.0,
                              _experiment_context={"experiment_id": run_name, "run_name": run_name})
    budget = adapter._RealBudget(args=args, planned=4)
    counters = {"N_plan": 4, "N_attempt": 0, "N_valid": 0, "N_pass": 0, "N_invalid": 0}
    # local dataset 以 input 推导 item 身份；同题不同场景必须有不同 case。
    data = [{"input": {"case": case, "task_id": task_id, "prompt": (adapter.BASELINE_ROOT / "prompts" / f"{task_id}.md").read_text(encoding="utf-8")},
             "expected_output": None, "metadata": {"case": case, "task_id": task_id, "trial_id": f"{index:02d}-{case}"}}
            for index, (case, task_id) in enumerate(CASES, 1)]
    summary["items"] = []
    summary["synthetic_trials"] = "running"
    _save(root, summary)
    client = Langfuse(public_key=public, secret_key=secret, base_url=BASE_URL,
                      tracing_enabled=True, flush_at=512, flush_interval=10)
    if not client.auth_check():
        client.shutdown()
        raise Blocked("Langfuse auth_check 失败")
    instrumentor = adapter._prepare_span_instrumentor(client)

    async def task(*, item: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        """只在调用边界临时指定 loopback 地址和缺失 grader，不改真实配置文件。"""
        args._current_experiment_item = item
        case = item["metadata"]["case"]
        old_base, old_grader = adapter.REAL_API_BASE, adapter.GRADER_PATH
        try:
            with adapter._ScriptedChatServer(_steps(case)) as server:
                adapter.REAL_API_BASE = server.base_url
                if case == "missing_grader":
                    adapter.GRADER_PATH = root / "intentionally-absent-grader.py"
                output = await adapter._real_task_runner(args=args, langfuse=client,
                    config_path=root / "config" / f"{item['metadata']['trial_id']}.json",
                    run_root=root, budget=budget, counters=counters)
                output["synthetic_sse_requests"] = len(server.server.requests)
                output["usage_mode"] = "synthetic"
                adapter._write_json(Path(output["evidence_path"]), output)
                summary["items"].append({"input": item["input"], "case": case, "output": output})
                _save(root, summary)
                return output
        finally:
            adapter.REAL_API_BASE, adapter.GRADER_PATH = old_base, old_grader

    def score(*, output: dict[str, Any], **_kwargs: Any) -> list[Any]:
        """保持正式入口的有效性门槛，invalid 不生成 repository_acceptance。"""
        if output.get("trial_validity") != "valid" or output.get("grade_outcome") not in {"pass", "fail"}:
            return []
        if output["grade_outcome"] == "pass" and output.get("boundary_passed") is not True:
            return []
        return [Evaluation(name="repository_acceptance", value=output["grade_outcome"], data_type="CATEGORICAL")]

    try:
        experiment = client.run_experiment(name="nanobot-local-platform-acceptance", run_name=run_name,
            experiment_id=run_name, data=data, task=task, evaluators=[score], max_concurrency=1,
            metadata={"usage_mode": "synthetic", "real_model_requests": 0, "grader": "v4"})
        for local, result in zip(summary["items"], experiment.item_results, strict=True):
            local["experiment_item_trace_id"] = result.trace_id
        summary["experiment_url"] = experiment.experiment_url
        summary["synthetic_counters"] = counters
        actual = [(item["output"]["trial_validity"], item["output"]["grade_outcome"]) for item in summary["items"]]
        if actual != EXPECTED:
            raise AssertionError(f"本地 trial 分类不符：{actual}")
        boundary = summary["items"][2]["output"]["grader"]
        if boundary.get("boundary_passed") is not False or (boundary.get("public_stage") or {}).get("status") != "skipped":
            raise AssertionError("清空公开测试未被归为边界失败/skipped")
        if counters != {"N_plan": 4, "N_attempt": 4, "N_valid": 3, "N_pass": 1, "N_invalid": 1}:
            raise AssertionError(f"合成 trial 分母不符：{counters}")
        summary["synthetic_trials"] = "pass"
        summary["ingest"] = "flushed_pending_readback"
    finally:
        instrumentor.uninstrument()
        client.flush()
        client.shutdown()
        summary["query_to"] = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()
        _save(root, summary)


def _pages(method: Any, deadline: float, **kwargs: Any) -> list[Any]:
    """完整遍历官方 cursor；请求重试关闭，所有页共享本次总截止时间。"""
    result, cursor = [], None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Public API 总 deadline 已到")
        page = method(cursor=cursor, limit=100,
                      request_options={"timeout_in_seconds": min(5, remaining), "max_retries": 0}, **kwargs)
        result.extend(page.data)
        cursor = page.meta.cursor
        if not cursor:
            return result


def _object_io(value: Any) -> dict[str, Any]:
    """本实例的 Experiment/tool IO 以原始 JSON 字符串返回，在 API 边界解析对象合同。"""
    decoded = json.loads(value) if isinstance(value, str) else value
    if not isinstance(decoded, dict):
        raise TypeError("平台对象型 input/output 不符合本轮 JSON 对象合同")
    return decoded


def _snapshot(api: Any, summary: dict[str, Any], deadline: float) -> tuple[list[str], dict[str, Any]]:
    """只检查本次完整集合，输出脱敏投影；模型正文不进入 summary。"""
    start, end = datetime.fromisoformat(summary["query_from"]), datetime.fromisoformat(summary["query_to"])
    window = {"from_start_time": start, "to_start_time": end}
    experiments = _pages(api.experiments.list, deadline, id=summary["experiment_id"], fields="core,metadata,scores", **window)
    items = _pages(api.experiments.list_items, deadline, experiment_id=summary["experiment_id"], fields="core,dataset,io,metadata,itemMetadata,experimentMetadata,scores", **window)
    missing = []
    if len(experiments) != 1 or experiments[0].id != summary["experiment_id"] or experiments[0].item_count != 4:
        missing.append("experiment 唯一记录")
    if any(s.name == "repository_acceptance" for e in experiments for s in (e.scores or [])):
        missing.append("出现非预期的 experiment 级 repository_acceptance")
    if len(items) != 4:
        missing.append(f"experiment items 数量={len(items)}，期望4")
    parsed_items = [(item, _object_io(item.input), _object_io(item.output)) for item in items]
    projection: dict[str, Any] = {"experiment_ids": [e.id for e in experiments], "items": []}
    for local in summary["items"]:
        output = local["output"]
        trial_id, trace_id = output["trial_id"], output["trace_id"]
        matches = [(item, input_value, output_value) for item, input_value, output_value in parsed_items if output_value.get("trial_id") == trial_id]
        if len(matches) != 1:
            missing.append(f"{trial_id}: 唯一 item")
            continue
        item, platform_input, platform_output = matches[0]
        if item.experiment_id != summary["experiment_id"] or item.experiment_name != summary["run_name"] or platform_input != local["input"] or platform_output != output or item.trace_id != trace_id or trace_id != local["experiment_item_trace_id"]:
            missing.append(f"{trial_id}: input/output/trace 关联")
        observations = _pages(api.observations.get_many, deadline, trace_id=trace_id,
                              fields="core,basic,io,metadata,model,usage", **window)
        by_id = {o.id: o for o in observations}
        agent = by_id.get(output["agent_span_id"])
        task = by_id.get(item.id)
        models = [o for o in observations if o.type == "GENERATION"]
        tools = [o for o in observations if (o.name or "").startswith("tool:")]
        if not agent or not task or task.name != "experiment-item-task" or agent.parent_observation_id != task.id:
            missing.append(f"{trial_id}: item/task→Agent")
        elif not by_id.get(task.parent_observation_id) or by_id[task.parent_observation_id].name != "experiment-item-run":
            missing.append(f"{trial_id}: item run→task")
        if len(models) != output["synthetic_sse_requests"] or len(tools) != output["tool_event_count"]:
            missing.append(f"{trial_id}: model/tool 数量")
        for observation in observations:
            if not observation.end_time or observation.end_time < observation.start_time:
                missing.append(f"{trial_id}: observation {observation.id} 未闭合")
            parent = by_id.get(observation.parent_observation_id)
            if parent and parent.end_time and observation.end_time and not (parent.start_time <= observation.start_time <= observation.end_time <= parent.end_time):
                missing.append(f"{trial_id}: observation {observation.id} 父子时间区间")
        if agent and any(o.parent_observation_id != agent.id for o in models + tools):
            missing.append(f"{trial_id}: Agent→model/tool")
        usage = output["usage"]
        # RunResult 是总量，generation 是明细；两者分别比较，绝不相加。
        if not usage or output["reported_tokens"] + output["estimated_tokens"] != usage["total_tokens"]:
            missing.append(f"{trial_id}: usage 来源拆分")
        if usage and (sum((m.usage_details or {}).get("total", 0) for m in models) != usage["total_tokens"]):
            missing.append(f"{trial_id}: generation usage 与 RunResult 总量")
        if local["case"] == "reference_pass" and not any(t.output and _object_io(t.output).get("status") == "tool.failed" for t in tools):
            missing.append(f"{trial_id}: 参数拒绝 failed")
        scores = _pages(api.scores.get_many, deadline, trace_id=trace_id, fields="subject", from_timestamp=start, to_timestamp=end)
        acceptance = [s for s in scores if s.name == "repository_acceptance"]
        expected_scores = [] if output["trial_validity"] != "valid" else [output["grade_outcome"]]
        if sorted(s.value for s in acceptance) != expected_scores:
            missing.append(f"{trial_id}: repository_acceptance 值/数量")
        for value in acceptance:
            if value.data_type != "CATEGORICAL" or value.project_id != summary["project"]["id"] or not value.subject or value.subject.kind != "observation" or value.subject.id != item.id or value.subject.trace_id != trace_id:
                missing.append(f"{trial_id}: score subject 归属")
        projection["items"].append({"trial_id": trial_id, "item_id": item.id, "trace_id": trace_id,
            "grade_outcome": platform_output.get("grade_outcome"), "usage": platform_output.get("usage"),
            "usage_source": platform_output.get("usage_source"), "usage_location": "experiment item output",
            "observations": [{"id": o.id, "name": o.name, "type": o.type, "parent": o.parent_observation_id,
                              "start": o.start_time, "end": o.end_time, "usage": o.usage_details} for o in observations],
            "scores": [{"id": s.id, "name": s.name, "value": s.value, "data_type": s.data_type,
                        "subject": s.subject.model_dump() if s.subject else None} for s in acceptance]})
    return missing, projection


def _readback(root: Path, summary: dict[str, Any], public: str, secret: str) -> None:
    """独立进程有限 poll，成功后新建 API 客户端做一次同窗口最终确认。"""
    import httpx
    from langfuse.api.core.api_error import ApiError
    deadline = time.monotonic() + 60
    missing: list[str] = ["尚未查询"]
    summary["readback"] = "failed"
    try:
        with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as http:
            api = _api(public, secret, http)
            while time.monotonic() < deadline:
                try:
                    missing, projection = _snapshot(api, summary, deadline)
                    summary["api_projection"] = projection
                    if not missing:
                        break
                except ApiError as error:
                    if error.status_code and 400 <= error.status_code < 500:
                        raise
                    missing = [f"API temporary error: {error.status_code}"]
                except httpx.TransportError as error:
                    missing = [f"API transport: {type(error).__name__}"]
                time.sleep(min(0.5, max(0, deadline - time.monotonic())))
        if missing:
            raise TimeoutError("; ".join(missing))
        with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as http:
            missing, projection = _snapshot(_api(public, secret, http), summary, deadline)
            summary["api_projection"] = projection
        if missing:
            raise AssertionError("最终新客户端确认：" + "; ".join(missing))
        summary.update(readback="pass", ingest="pass", status="pass")
        summary.pop("error", None)
    finally:
        summary["final_missing"] = missing
        summary["readback_deadline_seconds"] = 60
        summary["poll_interval_seconds"] = 0.5
        _save(root, summary)


def main() -> int:
    """run 只写入一次，readback 只查询已有实验；失败不伪造平台 PASS。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["run", "readback"])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.output.resolve()
    if root.is_relative_to(adapter.REPO_ROOT):
        parser.error("证据必须放在仓库外")
    if args.mode == "run":
        root.mkdir(parents=True, exist_ok=False)
        summary: dict[str, Any] = {"status": "running", "docker": {"status": "not_run"},
            "ingest": "not_run", "readback": "not_run", "ui": "not_checked", "base_url": BASE_URL,
            "real_model_counters": {"N_attempt": 0, "N_valid": 0, "N_pass": 0},
            "commands": [subprocess.list2cmdline([sys.executable, *sys.argv])],
            "synthetic_trials": "not_run", "experiment_id": None,
            "query_from": None, "query_to": None}
    else:
        summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
        if not summary.get("items") or not summary.get("query_to"):
            parser.error("没有已完成写入的实验可读回")
    try:
        if args.mode == "run":
            _start_service(summary)
            public, secret = _keys()
            _ready(summary, public, secret)
            _ingest(root, summary, public, secret)
            # exporter 完全退出后，交给无 exporter 状态的新进程查询。
            command = [sys.executable, str(Path(__file__).resolve()), "readback", "--output", str(root)]
            summary["commands"].append(subprocess.list2cmdline(command))
            _save(root, summary)
            return subprocess.run(command, timeout=80).returncode
        public, secret = _keys()
        _readback(root, summary, public, secret)
        return 0
    except Exception as error:
        summary["status"] = "blocked" if isinstance(error, Blocked) else "failed"
        # SDK HTTP 异常正文可能带上原始请求；只公开类型、状态和本入口自有错误。
        summary["error"] = {"type": type(error).__name__, "http_status": getattr(error, "status_code", None)}
        if isinstance(error, (Blocked, AssertionError, TimeoutError)):
            summary["error"]["reason"] = str(error)
        _save(root, summary)
        print(json.dumps({"status": summary["status"], "error": summary["error"], "summary": str(root / "summary.json")}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
