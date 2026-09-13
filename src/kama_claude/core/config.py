"""
运行配置加载器。

职责：定义全局配置模型，并合并默认值、TOML、.env 与环境变量。
架构位置：位于 Core 核心运行层，连接 IPC 服务、Agent 执行循环及各领域组件。
主要流程：按优先级读取配置来源，校验为 KamaConfig，供 Core、Runner 和客户端使用。
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kama_claude.core.config_loader import load_runtime_environment

_DEFAULT_HOST = "127.0.0.1"
_DEFAULT_PORT = 7437
_DEFAULT_LOG_LEVEL = "INFO"
_DEFAULT_LOG_FILE = "~/.kama/logs/core.log"
_DEFAULT_LOG_FORMAT = "text"
_DEFAULT_CONFIG_PATH = "~/.kama/config.toml"

# 从本文件（src/kama_claude/core/config.py）上溯到工作区根的层级数
# core → kama_claude → src → 仓库根 → 工作区根
_WORKSPACE_ROOT_LEVEL = 5


# 推导项目工作区根：按 src 布局上溯固定层级；层级不足（如已打包安装）时回退到当前工作目录
def _workspace_root() -> Path:
    here = Path(__file__).resolve()
    if len(here.parents) > _WORKSPACE_ROOT_LEVEL:
        return here.parents[_WORKSPACE_ROOT_LEVEL]
    return Path.cwd()


# 默认会话目录：工作区根下的 .kama/sessions，随项目整体搬迁，不写死盘符
def _default_sessions_dir() -> str:
    return str(_workspace_root() / ".kama" / "sessions")
_DEFAULT_MAX_STEPS = 20
_DEFAULT_MODEL = "claude-sonnet-4-6"
_DEFAULT_TRACE_FILE = "~/.kama/traces/daemon.jsonl"


@dataclass
class LoggingConfig:
    """日志配置：级别、输出文件与格式（text/json）。"""

    level: str = _DEFAULT_LOG_LEVEL
    file: str = _DEFAULT_LOG_FILE
    format: str = _DEFAULT_LOG_FORMAT  # "text" | "json"


@dataclass
class AgentConfig:
    """agent 运行配置：单次 run 的最大步骤数与 act/verify 闭环行为开关。"""

    max_steps: int = _DEFAULT_MAX_STEPS
    # 相邻只读调用（语义层 READ+NONE）并行执行；bash/write/未知工具不受影响
    parallel_reads: bool = True
    # 写后验证提醒：本步有结构化写成功且其后无验证成功时，向 tool_result 消息注入一次提醒
    verify_reminder: bool = True
    # 后台子代理完成推送：任务结束后在下一步 LLM 调用前注入 <task-notification>
    subagent_notify: bool = True
    # 终止前验证提醒（A2）：end_turn 且 run 内有未验证的结构化改动时注入一次提醒并继续一步
    verify_before_end: bool = True
    # doom-loop L1 提醒：同工具同参数严格连续 ≥3 次调用时注入一次换路提醒
    doom_loop_reminder: bool = True
    # 会话结束仪式（D2）：end_turn 且 run 内有结构化改动时注入一次交接提醒
    # （提交产物/更新计划/写笔记）；默认关闭=现状，批测 baseline 零漂移
    session_end_ritual: bool = False
    # 长任务纪律提示（D4）：system prompt 追加"先拆解/逐项推进/里程碑记笔记/随手验证"
    # 工作约定段；默认关闭=现状，diag_longhorizon 等长任务场景显式开启
    long_task_discipline: bool = False
    # git checkpoints（D3）：结构化写后验证通过的步骤自动 git add -A + commit
    # （kama: checkpoint 前缀）；默认关闭=现状（R2：避免污染用户 git 历史）
    auto_commit_checkpoints: bool = False


@dataclass
class LlmConfig:
    """LLM 配置：默认模型与选型策略。"""

    default_model: str = _DEFAULT_MODEL
    router: str = "static"  # "static" | "rule_based" (S4) | "cost_budget" (S6)


@dataclass
class TraceConfig:
    """trace 配置：是否启用、输出文件、是否记录完整 LLM 载荷。"""

    enabled: bool = True
    file: str = _DEFAULT_TRACE_FILE
    include_llm_payload: bool = True  # false 时 LLM 记录只保留摘要


@dataclass
class PermissionConfig:
    """权限审批配置：run 级模式、沙箱载体与工具调用等待审批的超时秒数。"""

    # "ask" 交互审批（现状默认）；"auto" ASK 自动放行；"sandbox" 决策同 auto
    # 且 bash 执行落 WSL2/Docker 载体——deny 规则与 always-deny 仍硬生效
    mode: str = "ask"
    timeout_s: float = 60.0  # 审批超时秒数；0 表示不超时
    # sandbox 档执行载体："auto"（wsl 优先，docker 兜底）| "wsl" | "docker"
    sandbox_carrier: str = "auto"
    sandbox_wsl_distro: str | None = None    # WSL 发行版名；None 用默认发行版
    sandbox_docker_image: str | None = None  # Docker 镜像；None 用内置默认


@dataclass
class CompactionConfig:
    """上下文压缩配置：自动触发阈值与 tool_result 截断规则。"""

    # context_pct 自动压缩阈值（0=禁用；对齐 Claude Code 默认开启的自动压缩）
    auto_threshold: float = 0.8
    tool_result_limit: int = 8_000  # tool_result 截断触发字符数
    tool_result_keep: int = 4_000   # 截断后保留的前缀字符数


@dataclass
class ActionsConfig:
    """动作语义层配置（Phase 3）：tracker 开关。

    纯记录、无干预、零阈值——Recovery 的干预与阈值开关留给未来 [recovery] 段。
    """

    enabled: bool = True


@dataclass
class McpServerConfig:
    """单个 MCP 服务器的连接与启动参数。"""

    name: str
    transport: str = "stdio"       # "stdio" | "tcp"
    command: str = ""              # stdio 专用：可执行文件路径
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    host: str = "localhost"        # tcp 专用
    port: int = 3000               # tcp 专用


@dataclass
class McpConfig:
    """MCP 服务器列表的聚合配置。"""

    servers: list[McpServerConfig] = field(default_factory=list)


@dataclass
class KamaConfig:
    """daemon 的运行时总配置，聚合 host/port 与各子模块配置。"""

    host: str = _DEFAULT_HOST
    port: int = _DEFAULT_PORT
    sessions_dir: str = field(default_factory=_default_sessions_dir)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    llm: LlmConfig = field(default_factory=LlmConfig)
    trace: TraceConfig = field(default_factory=TraceConfig)
    permission: PermissionConfig = field(default_factory=PermissionConfig)
    compaction: CompactionConfig = field(default_factory=CompactionConfig)
    actions: ActionsConfig = field(default_factory=ActionsConfig)
    mcp: McpConfig = field(default_factory=McpConfig)


# 构建并返回运行时配置：默认值 → 全局 TOML → 项目本地 TOML → .env → 系统环境变量（后者优先级最高）
def get_config() -> KamaConfig:
    # 运行时 dotenv 必须在任何配置读取之前加载一次，且只从可信来源加载：
    # 显式 KAMA_ENV_FILE → ~/.kama/.env → 开发态源码根 .env（见 config_loader）。
    # daemon 级配置，不做 per-session / per-step 重复扫描；已存在的进程环境变量永不被覆盖。
    load_runtime_environment()

    config = KamaConfig()

    # 若显式指定 KAMA_CONFIG，只读该文件；否则按优先级叠加：全局 → 项目本地
    explicit = os.environ.get("KAMA_CONFIG")
    if explicit:
        config_paths = [Path(explicit).expanduser()]
    else:
        config_paths = [
            Path(_DEFAULT_CONFIG_PATH).expanduser(),
            Path(".kama/config.toml"),
        ]

    for config_path in config_paths:
        if config_path.exists():
            try:
                with open(config_path, "rb") as f:
                    data = tomllib.load(f)
            except tomllib.TOMLDecodeError as e:
                raise SystemExit(f"Config parse error ({config_path}): {e}") from e
            _apply_toml(config, data)

    _apply_env(config)
    return config


# 将已解析的 TOML 根表写入 config；未知小节或类型错误时退出进程
def _apply_toml(config: KamaConfig, data: dict[str, Any]) -> None:
    known_top = {
        "core", "logging", "agent", "llm", "trace",
        "permission", "compaction", "actions", "mcp",
    }
    unknown = set(data.keys()) - known_top
    if unknown:
        raise SystemExit(f"Unknown top-level config keys: {', '.join(sorted(unknown))}")

    if "core" in data:
        core = data["core"]
        if not isinstance(core, dict):
            raise SystemExit("Config error: [core] must be a table")
        unknown_core: set[str] = set(core.keys()) - {"host", "port", "sessions_dir"}
        if unknown_core:
            raise SystemExit(f"Unknown [core] keys: {', '.join(sorted(unknown_core))}")
        if "host" in core:
            val = core["host"]
            if not isinstance(val, str):
                raise SystemExit("Config error: core.host must be a string")
            config.host = val
        if "port" in core:
            val = core["port"]
            if not isinstance(val, int):
                raise SystemExit("Config error: core.port must be an integer")
            config.port = val
        if "sessions_dir" in core:
            val = core["sessions_dir"]
            if not isinstance(val, str):
                raise SystemExit("Config error: core.sessions_dir must be a string")
            config.sessions_dir = val

    if "logging" in data:
        log = data["logging"]
        if not isinstance(log, dict):
            raise SystemExit("Config error: [logging] must be a table")
        unknown_log: set[str] = set(log.keys()) - {"level", "file", "format"}
        if unknown_log:
            raise SystemExit(f"Unknown [logging] keys: {', '.join(sorted(unknown_log))}")
        for key in ("level", "file", "format"):
            if key in log:
                val = log[key]
                if not isinstance(val, str):
                    raise SystemExit(f"Config error: logging.{key} must be a string")
                setattr(config.logging, key, val)

    if "agent" in data:
        agent = data["agent"]
        if not isinstance(agent, dict):
            raise SystemExit("Config error: [agent] must be a table")
        unknown_agent: set[str] = set(agent.keys()) - {
            "max_steps", "parallel_reads", "verify_reminder", "subagent_notify",
            "verify_before_end", "doom_loop_reminder", "session_end_ritual",
            "long_task_discipline", "auto_commit_checkpoints",
        }
        if unknown_agent:
            raise SystemExit(f"Unknown [agent] keys: {', '.join(sorted(unknown_agent))}")
        if "max_steps" in agent:
            val = agent["max_steps"]
            if not isinstance(val, int) or val <= 0:
                raise SystemExit("Config error: agent.max_steps must be a positive integer")
            config.agent.max_steps = val
        for key in ("parallel_reads", "verify_reminder", "subagent_notify",
                    "verify_before_end", "doom_loop_reminder", "session_end_ritual",
                    "long_task_discipline", "auto_commit_checkpoints"):
            if key in agent:
                val = agent[key]
                if not isinstance(val, bool):
                    raise SystemExit(f"Config error: agent.{key} must be a boolean")
                setattr(config.agent, key, val)

    if "llm" in data:
        llm = data["llm"]
        if not isinstance(llm, dict):
            raise SystemExit("Config error: [llm] must be a table")
        unknown_llm: set[str] = set(llm.keys()) - {"default_model", "router"}
        if unknown_llm:
            raise SystemExit(f"Unknown [llm] keys: {', '.join(sorted(unknown_llm))}")
        if "default_model" in llm:
            val = llm["default_model"]
            if not isinstance(val, str):
                raise SystemExit("Config error: llm.default_model must be a string")
            config.llm.default_model = val
        if "router" in llm:
            val = llm["router"]
            if not isinstance(val, str):
                raise SystemExit("Config error: llm.router must be a string")
            config.llm.router = val

    if "trace" in data:
        trace = data["trace"]
        if not isinstance(trace, dict):
            raise SystemExit("Config error: [trace] must be a table")
        unknown_trace: set[str] = set(trace.keys()) - {"enabled", "file", "include_llm_payload"}
        if unknown_trace:
            raise SystemExit(f"Unknown [trace] keys: {', '.join(sorted(unknown_trace))}")
        if "enabled" in trace:
            val = trace["enabled"]
            if not isinstance(val, bool):
                raise SystemExit("Config error: trace.enabled must be a boolean")
            config.trace.enabled = val
        if "file" in trace:
            val = trace["file"]
            if not isinstance(val, str):
                raise SystemExit("Config error: trace.file must be a string")
            config.trace.file = val
        if "include_llm_payload" in trace:
            val = trace["include_llm_payload"]
            if not isinstance(val, bool):
                raise SystemExit("Config error: trace.include_llm_payload must be a boolean")
            config.trace.include_llm_payload = val

    if "permission" in data:
        perm = data["permission"]
        if not isinstance(perm, dict):
            raise SystemExit("Config error: [permission] must be a table")
        unknown_perm: set[str] = set(perm.keys()) - {
            "timeout_s", "mode", "sandbox_carrier",
            "sandbox_wsl_distro", "sandbox_docker_image",
        }
        if unknown_perm:
            raise SystemExit(f"Unknown [permission] keys: {', '.join(sorted(unknown_perm))}")
        if "mode" in perm:
            val = perm["mode"]
            if not isinstance(val, str) or val not in ("ask", "auto", "sandbox"):
                raise SystemExit(
                    "Config error: permission.mode must be 'ask', 'auto' or 'sandbox'"
                )
            config.permission.mode = val
        if "sandbox_carrier" in perm:
            val = perm["sandbox_carrier"]
            if not isinstance(val, str) or val not in ("auto", "wsl", "docker"):
                raise SystemExit(
                    "Config error: permission.sandbox_carrier must be "
                    "'auto', 'wsl' or 'docker'"
                )
            config.permission.sandbox_carrier = val
        for key in ("sandbox_wsl_distro", "sandbox_docker_image"):
            if key in perm:
                val = perm[key]
                if not isinstance(val, str) or not val:
                    raise SystemExit(f"Config error: permission.{key} must be a non-empty string")
                setattr(config.permission, key, val)
        if "timeout_s" in perm:
            val = perm["timeout_s"]
            if not isinstance(val, (int, float)) or val < 0:
                raise SystemExit("Config error: permission.timeout_s must be a non-negative number")
            config.permission.timeout_s = float(val)

    if "compaction" in data:
        comp = data["compaction"]
        if not isinstance(comp, dict):
            raise SystemExit("Config error: [compaction] must be a table")
        comp_keys = {"auto_threshold", "tool_result_limit", "tool_result_keep"}
        unknown_comp: set[str] = set(comp.keys()) - comp_keys
        if unknown_comp:
            raise SystemExit(f"Unknown [compaction] keys: {', '.join(sorted(unknown_comp))}")
        if "auto_threshold" in comp:
            val = comp["auto_threshold"]
            if not isinstance(val, (int, float)) or not (0.0 <= val <= 1.0):
                raise SystemExit("Config error: compaction.auto_threshold must be between 0 and 1")
            config.compaction.auto_threshold = float(val)
        if "tool_result_limit" in comp:
            val = comp["tool_result_limit"]
            if not isinstance(val, int) or val <= 0:
                raise SystemExit(
                "Config error: compaction.tool_result_limit must be a positive integer"
            )
            config.compaction.tool_result_limit = val
        if "tool_result_keep" in comp:
            val = comp["tool_result_keep"]
            if not isinstance(val, int) or val <= 0:
                raise SystemExit(
                "Config error: compaction.tool_result_keep must be a positive integer"
            )
            config.compaction.tool_result_keep = val

    if "actions" in data:
        actions = data["actions"]
        if not isinstance(actions, dict):
            raise SystemExit("Config error: [actions] must be a table")
        # Phase 3 只有开关，没有任何阈值键（Recovery 的阈值届时放 [recovery]）
        unknown_actions: set[str] = set(actions.keys()) - {"enabled"}
        if unknown_actions:
            raise SystemExit(f"Unknown [actions] keys: {', '.join(sorted(unknown_actions))}")
        if "enabled" in actions:
            val = actions["enabled"]
            if not isinstance(val, bool):
                raise SystemExit("Config error: actions.enabled must be a boolean")
            config.actions.enabled = val

    if "mcp" in data:
        mcp = data["mcp"]
        if not isinstance(mcp, dict):
            raise SystemExit("Config error: [mcp] must be a table")
        unknown_mcp: set[str] = set(mcp.keys()) - {"servers"}
        if unknown_mcp:
            raise SystemExit(f"Unknown [mcp] keys: {', '.join(sorted(unknown_mcp))}")
        servers_raw = mcp.get("servers", [])
        if not isinstance(servers_raw, list):
            raise SystemExit("Config error: mcp.servers must be an array of tables")
        for i, srv in enumerate(servers_raw):
            if not isinstance(srv, dict):
                raise SystemExit(f"Config error: mcp.servers[{i}] must be a table")
            name = srv.get("name")
            if not isinstance(name, str) or not name:
                raise SystemExit(f"Config error: mcp.servers[{i}].name must be a non-empty string")
            transport = srv.get("transport", "stdio")
            if transport not in ("stdio", "tcp"):
                raise SystemExit(
                    f"Config error: mcp.servers[{i}].transport must be 'stdio' or 'tcp'"
                )
            s = McpServerConfig(name=name, transport=transport)
            if "command" in srv:
                val = srv["command"]
                if not isinstance(val, str):
                    raise SystemExit(f"Config error: mcp.servers[{i}].command must be a string")
                s.command = val
            if "args" in srv:
                val = srv["args"]
                if not isinstance(val, list):
                    raise SystemExit(f"Config error: mcp.servers[{i}].args must be an array")
                s.args = [str(a) for a in val]
            if "env" in srv:
                val = srv["env"]
                if not isinstance(val, dict):
                    raise SystemExit(f"Config error: mcp.servers[{i}].env must be a table")
                s.env = {str(k): str(v) for k, v in val.items()}
            if "host" in srv:
                val = srv["host"]
                if not isinstance(val, str):
                    raise SystemExit(f"Config error: mcp.servers[{i}].host must be a string")
                s.host = val
            if "port" in srv:
                val = srv["port"]
                if not isinstance(val, int):
                    raise SystemExit(f"Config error: mcp.servers[{i}].port must be an integer")
                s.port = val
            config.mcp.servers.append(s)


# 用 KAMA_* 环境变量覆盖 config 中对应字段（若变量已设置）
def _apply_env(config: KamaConfig) -> None:
    host = os.environ.get("KAMA_HOST")
    if host is not None:
        config.host = host

    port_str = os.environ.get("KAMA_PORT")
    if port_str is not None:
        try:
            config.port = int(port_str)
        except ValueError:
            raise SystemExit(f"Config error: KAMA_PORT must be an integer, got: {port_str!r}")

    sessions_dir = os.environ.get("KAMA_SESSIONS_DIR")
    if sessions_dir is not None:
        config.sessions_dir = sessions_dir

    log_level = os.environ.get("KAMA_LOG_LEVEL")
    if log_level is not None:
        config.logging.level = log_level

    log_file = os.environ.get("KAMA_LOG_FILE")
    if log_file is not None:
        config.logging.file = log_file

    log_format = os.environ.get("KAMA_LOG_FORMAT")
    if log_format is not None:
        config.logging.format = log_format

    max_steps_str = os.environ.get("KAMA_MAX_STEPS")
    if max_steps_str is not None:
        try:
            val = int(max_steps_str)
            if val <= 0:
                raise SystemExit(
                    "Config error: KAMA_MAX_STEPS must be a positive integer,"
                    f" got: {max_steps_str!r}"
                )
            config.agent.max_steps = val
        except ValueError:
            raise SystemExit(
                f"Config error: KAMA_MAX_STEPS must be an integer, got: {max_steps_str!r}"
            )

    default_model = os.environ.get("KAMA_LLM_DEFAULT_MODEL")
    if default_model is not None:
        config.llm.default_model = default_model

    parallel_reads = os.environ.get("KAMA_PARALLEL_READS")
    if parallel_reads is not None:
        config.agent.parallel_reads = parallel_reads.lower() not in ("0", "false", "no")

    verify_reminder = os.environ.get("KAMA_VERIFY_REMINDER")
    if verify_reminder is not None:
        config.agent.verify_reminder = verify_reminder.lower() not in ("0", "false", "no")

    subagent_notify = os.environ.get("KAMA_SUBAGENT_NOTIFY")
    if subagent_notify is not None:
        config.agent.subagent_notify = subagent_notify.lower() not in ("0", "false", "no")

    verify_before_end = os.environ.get("KAMA_VERIFY_BEFORE_END")
    if verify_before_end is not None:
        config.agent.verify_before_end = verify_before_end.lower() not in ("0", "false", "no")

    doom_loop_reminder = os.environ.get("KAMA_DOOM_LOOP_REMINDER")
    if doom_loop_reminder is not None:
        config.agent.doom_loop_reminder = doom_loop_reminder.lower() not in ("0", "false", "no")

    session_end_ritual = os.environ.get("KAMA_SESSION_END_RITUAL")
    if session_end_ritual is not None:
        config.agent.session_end_ritual = session_end_ritual.lower() not in ("0", "false", "no")

    long_task_discipline = os.environ.get("KAMA_LONG_TASK_DISCIPLINE")
    if long_task_discipline is not None:
        config.agent.long_task_discipline = long_task_discipline.lower() not in ("0", "false", "no")

    auto_commit_checkpoints = os.environ.get("KAMA_AUTO_COMMIT_CHECKPOINTS")
    if auto_commit_checkpoints is not None:
        config.agent.auto_commit_checkpoints = (
            auto_commit_checkpoints.lower() not in ("0", "false", "no")
        )

    trace_enabled = os.environ.get("KAMA_TRACE_ENABLED")
    if trace_enabled is not None:
        config.trace.enabled = trace_enabled.lower() not in ("0", "false", "no")

    trace_file = os.environ.get("KAMA_TRACE_FILE")
    if trace_file is not None:
        config.trace.file = trace_file

    trace_payload = os.environ.get("KAMA_TRACE_INCLUDE_LLM_PAYLOAD")
    if trace_payload is not None:
        config.trace.include_llm_payload = trace_payload.lower() not in ("0", "false", "no")

    perm_mode = os.environ.get("KAMA_PERMISSION_MODE")
    if perm_mode is not None:
        if perm_mode not in ("ask", "auto", "sandbox"):
            raise SystemExit(
                f"Config error: KAMA_PERMISSION_MODE must be 'ask', 'auto' or "
                f"'sandbox', got: {perm_mode!r}"
            )
        config.permission.mode = perm_mode

    perm_carrier = os.environ.get("KAMA_SANDBOX_CARRIER")
    if perm_carrier is not None:
        if perm_carrier not in ("auto", "wsl", "docker"):
            raise SystemExit(
                f"Config error: KAMA_SANDBOX_CARRIER must be 'auto', 'wsl' or "
                f"'docker', got: {perm_carrier!r}"
            )
        config.permission.sandbox_carrier = perm_carrier

    perm_timeout = os.environ.get("KAMA_PERMISSION_TIMEOUT_S")
    if perm_timeout is not None:
        try:
            perm_timeout_val = float(perm_timeout)
            if perm_timeout_val < 0:
                raise SystemExit(
                    f"Config error: KAMA_PERMISSION_TIMEOUT_S must be >= 0, got: {perm_timeout!r}"
                )
            config.permission.timeout_s = perm_timeout_val
        except ValueError:
            raise SystemExit(
                f"Config error: KAMA_PERMISSION_TIMEOUT_S must be a number, got: {perm_timeout!r}"
            )

    compact_threshold = os.environ.get("KAMA_COMPACT_THRESHOLD")
    if compact_threshold is not None:
        try:
            compact_threshold_val = float(compact_threshold)
            if not (0.0 <= compact_threshold_val <= 1.0):
                raise SystemExit(
                    "Config error: KAMA_COMPACT_THRESHOLD must be between 0 and 1, "
                    f"got: {compact_threshold!r}"
                )
            config.compaction.auto_threshold = compact_threshold_val
        except ValueError:
            raise SystemExit(
                f"Config error: KAMA_COMPACT_THRESHOLD must be a number, got: {compact_threshold!r}"
            )

    compact_tool_limit = os.environ.get("KAMA_COMPACT_TOOL_LIMIT")
    if compact_tool_limit is not None:
        try:
            compact_tool_limit_val = int(compact_tool_limit)
            if compact_tool_limit_val <= 0:
                raise SystemExit(
                    "Config error: KAMA_COMPACT_TOOL_LIMIT must be a positive integer, "
                    f"got: {compact_tool_limit!r}"
                )
            config.compaction.tool_result_limit = compact_tool_limit_val
        except ValueError:
            raise SystemExit(
                "Config error: KAMA_COMPACT_TOOL_LIMIT must be an integer, "
                f"got: {compact_tool_limit!r}"
            )

    compact_tool_keep = os.environ.get("KAMA_COMPACT_TOOL_KEEP")
    if compact_tool_keep is not None:
        try:
            compact_tool_keep_val = int(compact_tool_keep)
            if compact_tool_keep_val <= 0:
                raise SystemExit(
                    "Config error: KAMA_COMPACT_TOOL_KEEP must be a positive integer, "
                    f"got: {compact_tool_keep!r}"
                )
            config.compaction.tool_result_keep = compact_tool_keep_val
        except ValueError:
            raise SystemExit(
                "Config error: KAMA_COMPACT_TOOL_KEEP must be an integer, "
                f"got: {compact_tool_keep!r}"
            )
