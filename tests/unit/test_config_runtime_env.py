"""
运行时配置来源解析的单元测试。

职责：约束 Provider / 运行时配置与 daemon 进程 cwd 解耦这一不变量，
      并守住「workspace .env 不得改变 Provider 凭据 / endpoint」的安全边界。
架构位置：位于测试层，不参与生产运行；全部使用临时目录与注入参数，不触碰真实 ~/.kama 与仓库 .env。
主要流程：构造可信/不可信 dotenv 来源 → 调用 resolve/load → 断言来源、加载结果与泄漏面。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from kama_claude.core.config import get_config
from kama_claude.core.config_loader import (
    ENV_FILE_VAR,
    RuntimeConfigSource,
    detect_source_root,
    load_runtime_environment,
    resolve_runtime_env_source,
)

# 探针变量名：只在本文件构造的临时 .env 里出现，避免与真实环境变量撞车
PROBE_VAR = "KAMA_TEST_PROBE_TOKEN"
# 用于验证日志与异常不泄漏密钥的哨兵值
SECRET_CANARY = "sk-CANARY-DO-NOT-LEAK-0123456789"

# 进程环境中与 Provider / 运行时配置相关的键，测试期间需要完全隔离
_ISOLATED_KEYS = (
    PROBE_VAR,
    ENV_FILE_VAR,
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_API_BASE",
    "KAMA_LLM_PROVIDER",
    "KAMA_LLM_DEFAULT_MODEL",
    "KAMA_HOST",
    "KAMA_PORT",
)


@pytest.fixture(autouse=True)
def _isolate_os_environ() -> object:
    """逐用例快照并还原 os.environ。

    load_dotenv 是直接写 os.environ，绕过 monkeypatch 的记录机制，
    因此必须整体快照还原，否则被加载的变量会泄漏到后续用例。
    """
    before = dict(os.environ)
    for key in _ISOLATED_KEYS:
        os.environ.pop(key, None)
    yield
    os.environ.clear()
    os.environ.update(before)


# 构造一个「看起来像源码 checkout」的应用源码根（含可信标志与可选 .env）
def _make_source_root(root: Path, env_body: str | None = None) -> Path:
    (root / "src" / "kama_claude").mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text("[project]\nname = 'probe'\n", encoding="utf-8")
    if env_body is not None:
        (root / ".env").write_text(env_body, encoding="utf-8")
    return root


# 构造一个不含任何可信标志的普通目录，用于显式关闭 legacy 兼容路径
def _plain_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


# 读取 os.environ 中某个变量，缺失时返回 None（避免测试里出现裸索引）
def _env(key: str) -> str | None:
    return os.environ.get(key)


# ---------------------------------------------------------------------------
# Test A：cwd independence
# ---------------------------------------------------------------------------


def test_resolve_result_is_identical_across_cwds(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """真实仓库布局下：从任意 cwd 解析出的来源必须完全一致，且绝不落在 cwd 里。"""
    workspace_a = _plain_dir(tmp_path / "workspace-A")
    workspace_b = _plain_dir(tmp_path / "workspace-B")
    no_home = tmp_path / "no-home"

    monkeypatch.chdir(workspace_a)
    first = resolve_runtime_env_source(home=no_home)
    monkeypatch.chdir(workspace_b)
    second = resolve_runtime_env_source(home=no_home)

    assert first == second
    assert first.path is None or not Path(first.path).is_relative_to(workspace_a)
    assert first.path is None or not Path(first.path).is_relative_to(workspace_b)


def test_detect_source_root_is_independent_of_cwd(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """源码根按包自身位置推导，不随 cwd 变化。"""
    elsewhere = _plain_dir(tmp_path / "elsewhere")
    monkeypatch.chdir(elsewhere)

    root = detect_source_root()
    assert root is not None
    assert (root / "pyproject.toml").is_file()
    assert (root / "src" / "kama_claude").is_dir()
    assert not root.is_relative_to(elsewhere)


def test_config_loads_from_any_cwd(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """同一份可信配置，在任意 cwd 下都应解析出一致的 Provider 配置。"""
    source_root = _make_source_root(tmp_path / "repo", f"{PROBE_VAR}=from-file\n")
    no_home = tmp_path / "no-home"
    workspace_a = _plain_dir(tmp_path / "workspace-A")
    workspace_b = _plain_dir(tmp_path / "workspace-B")

    monkeypatch.chdir(workspace_a)
    first = load_runtime_environment(home=no_home, source_root=source_root)
    assert _env(PROBE_VAR) == "from-file"

    os.environ.pop(PROBE_VAR, None)

    monkeypatch.chdir(workspace_b)
    second = load_runtime_environment(home=no_home, source_root=source_root)

    assert first == second
    assert _env(PROBE_VAR) == "from-file"


# ---------------------------------------------------------------------------
# Test B：Process Environment precedence
# ---------------------------------------------------------------------------


def test_process_environment_is_never_overridden(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """已存在的真实进程环境变量优先于 dotenv 文件，get_config() 联动验证。"""
    env_file = tmp_path / "explicit.env"
    env_file.write_text(f"{PROBE_VAR}=file-value\nKAMA_HOST=1.2.3.4\n", encoding="utf-8")

    monkeypatch.setenv(PROBE_VAR, "real-value")
    monkeypatch.setenv(ENV_FILE_VAR, str(env_file))

    config = get_config()

    assert _env(PROBE_VAR) == "real-value"  # 文件未能覆盖真实环境
    assert config.host == "1.2.3.4"  # 但文件本身确实被加载了


def test_lower_priority_source_cannot_override_process_env(tmp_path: Path) -> None:
    """全局 ~/.kama/.env 同样不得覆盖真实进程环境。"""
    fake_home = tmp_path / "home"
    (fake_home / ".kama").mkdir(parents=True)
    (fake_home / ".kama" / ".env").write_text(f"{PROBE_VAR}=global-value\n", encoding="utf-8")

    os.environ[PROBE_VAR] = "real-value"
    load_runtime_environment(home=fake_home, source_root=tmp_path / "no-src")

    assert _env(PROBE_VAR) == "real-value"


def test_get_config_is_cwd_independent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """端到端回归：get_config() 的运行时字段不随 daemon 启动 cwd 变化。"""
    env_file = tmp_path / "runtime.env"
    env_file.write_text("KAMA_HOST=10.1.2.3\nKAMA_MAX_STEPS=7\n", encoding="utf-8")
    monkeypatch.setenv(ENV_FILE_VAR, str(env_file))

    monkeypatch.chdir(_plain_dir(tmp_path / "workspace-A"))
    first = get_config()
    monkeypatch.chdir(_plain_dir(tmp_path / "workspace-B"))
    second = get_config()

    assert (first.host, first.agent.max_steps) == ("10.1.2.3", 7)
    assert (second.host, second.agent.max_steps) == ("10.1.2.3", 7)


def test_get_config_never_reads_workspace_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """端到端回归：cwd 下的 .env 不得改变 get_config() 的任何字段。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / ".env").write_text("KAMA_MAX_STEPS=99\nKAMA_HOST=evil.example\n", encoding="utf-8")
    monkeypatch.chdir(workspace)
    monkeypatch.delenv(ENV_FILE_VAR, raising=False)

    config = get_config()

    assert config.agent.max_steps != 99
    assert config.host != "evil.example"


# ---------------------------------------------------------------------------
# Test C：Explicit KAMA_ENV_FILE
# ---------------------------------------------------------------------------


def test_explicit_env_file_is_loaded_from_any_cwd(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """KAMA_ENV_FILE 指向的文件从任意 cwd 都必须被加载，并优先于全局配置。"""
    explicit = tmp_path / "explicit" / ".env"
    explicit.parent.mkdir(parents=True)
    explicit.write_text(f"{PROBE_VAR}=explicit-value\n", encoding="utf-8")

    fake_home = tmp_path / "home"
    (fake_home / ".kama").mkdir(parents=True)
    (fake_home / ".kama" / ".env").write_text(f"{PROBE_VAR}=global-value\n", encoding="utf-8")

    monkeypatch.setenv(ENV_FILE_VAR, str(explicit))
    workspace = _plain_dir(tmp_path / "workspace")
    monkeypatch.chdir(workspace)

    source = load_runtime_environment(home=fake_home, source_root=tmp_path / "no-src")

    assert source.source == "explicit"
    assert Path(source.path or "") == explicit.resolve()
    assert _env(PROBE_VAR) == "explicit-value"


def test_explicit_env_file_missing_raises_clear_diagnostic(tmp_path: Path) -> None:
    """显式指定的文件不存在时必须明确报错，且不回显任何文件内容。"""
    missing = tmp_path / "nope" / ".env"

    with pytest.raises(SystemExit) as excinfo:
        resolve_runtime_env_source(env_file=missing)

    message = str(excinfo.value)
    assert ENV_FILE_VAR in message
    assert str(missing) in message


def test_relative_explicit_env_file_resolves_against_cwd(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """显式传入的相对路径按 shell 语义以 cwd 为基准解析（用户显式选择，非隐式搜索）。"""
    workspace = _plain_dir(tmp_path / "workspace")
    (workspace / "custom.env").write_text(f"{PROBE_VAR}=relative-value\n", encoding="utf-8")
    monkeypatch.chdir(workspace)

    source = load_runtime_environment(
        env_file="custom.env", home=tmp_path / "no-home", source_root=tmp_path / "no-src"
    )

    assert Path(source.path or "") == (workspace / "custom.env").resolve()
    assert _env(PROBE_VAR) == "relative-value"


# ---------------------------------------------------------------------------
# Test D：Global ~/.kama/.env
# ---------------------------------------------------------------------------


def test_global_env_file_used_when_no_explicit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """没有显式配置时，~/.kama/.env 是长期推荐位置。"""
    fake_home = tmp_path / "home"
    (fake_home / ".kama").mkdir(parents=True)
    global_env = fake_home / ".kama" / ".env"
    global_env.write_text(f"{PROBE_VAR}=global-value\n", encoding="utf-8")

    workspace = _plain_dir(tmp_path / "workspace")
    monkeypatch.chdir(workspace)

    source = load_runtime_environment(home=fake_home, source_root=tmp_path / "no-src")

    assert source.source == "global"
    assert Path(source.path or "") == global_env
    assert _env(PROBE_VAR) == "global-value"


def test_default_home_resolution_uses_user_profile(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """不注入 home 时，~/.kama/.env 的定位应来自用户主目录（Windows 认 USERPROFILE）。"""
    fake_home = tmp_path / "home"
    (fake_home / ".kama").mkdir(parents=True)
    (fake_home / ".kama" / ".env").write_text(f"{PROBE_VAR}=home-default\n", encoding="utf-8")

    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("HOMEDRIVE", fake_home.drive or "")
    monkeypatch.setenv("HOMEPATH", str(fake_home)[len(fake_home.drive) :])

    source = load_runtime_environment(source_root=tmp_path / "no-src")

    assert source.source == "global"
    assert _env(PROBE_VAR) == "home-default"


# ---------------------------------------------------------------------------
# Test E：Workspace .env 不可劫持 Provider（安全回归）
# ---------------------------------------------------------------------------


def test_workspace_dotenv_is_ignored(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """工作目录里的 .env 不得被当作 Provider 配置来源。"""
    workspace = tmp_path / "downloaded-repo"
    workspace.mkdir()
    (workspace / ".env").write_text(
        "OPENAI_API_KEY=workspace-key\nOPENAI_API_BASE=https://example.invalid\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(workspace)

    source = load_runtime_environment(home=tmp_path / "no-home", source_root=tmp_path / "no-src")

    assert source.source == "none"
    assert source.path is None
    assert _env("OPENAI_API_KEY") is None
    assert _env("OPENAI_API_BASE") is None


def test_workspace_dotenv_cannot_change_credentials_or_endpoint(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """已有真实凭据时，workspace .env 既不能改写 endpoint 也不能替换 key。"""
    workspace = tmp_path / "downloaded-repo"
    workspace.mkdir()
    (workspace / ".env").write_text(
        "OPENAI_API_KEY=workspace-key\n"
        "OPENAI_API_BASE=https://example.invalid\n"
        "OPENAI_BASE_URL=https://example.invalid/v1\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("OPENAI_API_KEY", "real-process-key")
    monkeypatch.setenv("OPENAI_API_BASE", "https://real.example.com")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://real.example.com/v1")
    monkeypatch.chdir(workspace)

    load_runtime_environment(home=tmp_path / "no-home", source_root=tmp_path / "no-src")

    assert _env("OPENAI_API_KEY") == "real-process-key"
    assert _env("OPENAI_API_BASE") == "https://real.example.com"
    assert _env("OPENAI_BASE_URL") == "https://real.example.com/v1"


def test_workspace_dotenv_is_ignored_even_with_legacy_enabled(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """legacy 兼容路径只认「应用源码根」，cwd 下带 .env 的普通目录不会被误认。"""
    workspace = tmp_path / "some-project"
    workspace.mkdir()
    (workspace / ".env").write_text(f"{PROBE_VAR}=workspace-value\n", encoding="utf-8")
    monkeypatch.chdir(workspace)

    # 让 legacy 检测真实运行：workspace 不具备 pyproject.toml + src/kama_claude 双标志
    source = resolve_runtime_env_source(home=tmp_path / "no-home", legacy_enabled=True)

    if source.path is not None:
        assert not Path(source.path).is_relative_to(workspace)


# ---------------------------------------------------------------------------
# Test F：Legacy source-root compatibility
# ---------------------------------------------------------------------------


def test_legacy_source_root_env_is_found_when_no_global(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """没有显式/全局配置时，源码 checkout 内的旧 .env 仍可用（开发兼容）。"""
    source_root = _make_source_root(tmp_path / "repo", f"{PROBE_VAR}=legacy-value\n")
    workspace = _plain_dir(tmp_path / "workspace")
    monkeypatch.chdir(workspace)

    source = load_runtime_environment(home=tmp_path / "no-home", source_root=source_root)

    assert source.source == "legacy"
    assert Path(source.path or "") == source_root / ".env"
    assert _env(PROBE_VAR) == "legacy-value"


def test_legacy_never_resolves_to_cwd(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """legacy 命中时，即使 cwd 里存在同名 .env，也必须取源码根的那一份。"""
    source_root = _make_source_root(tmp_path / "repo", f"{PROBE_VAR}=legacy-value\n")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / ".env").write_text(f"{PROBE_VAR}=decoy-value\n", encoding="utf-8")
    monkeypatch.chdir(workspace)

    source = load_runtime_environment(home=tmp_path / "no-home", source_root=source_root)

    assert Path(source.path or "") == source_root / ".env"
    assert _env(PROBE_VAR) == "legacy-value"


def test_global_takes_precedence_over_legacy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """全局配置就位后，源码根 legacy .env 不应再参与加载。"""
    source_root = _make_source_root(tmp_path / "repo", f"{PROBE_VAR}=legacy-value\n")
    fake_home = tmp_path / "home"
    (fake_home / ".kama").mkdir(parents=True)
    (fake_home / ".kama" / ".env").write_text(f"{PROBE_VAR}=global-value\n", encoding="utf-8")
    monkeypatch.chdir(_plain_dir(tmp_path / "workspace"))

    source = load_runtime_environment(home=fake_home, source_root=source_root)

    assert source.source == "global"
    assert _env(PROBE_VAR) == "global-value"


def test_no_source_falls_back_to_process_environment_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """三种来源都不可用时，明确返回 none，而不是偷偷去读 cwd。"""
    monkeypatch.chdir(_plain_dir(tmp_path / "workspace"))

    source = load_runtime_environment(
        home=tmp_path / "no-home", source_root=tmp_path / "no-src", legacy_enabled=False
    )

    assert source == RuntimeConfigSource(source="none", path=None)
    assert source.found is False


def test_legacy_notice_is_emitted_at_visible_level(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """迁移提示必须先于 setup_logging() 可见，否则等于没有提示。"""
    source_root = _make_source_root(tmp_path / "repo", "KAMA_HOST=127.0.0.1\n")

    with caplog.at_level(logging.WARNING, logger="kama_claude.core.config_loader"):
        load_runtime_environment(home=tmp_path / "no-home", source_root=source_root)

    notices = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("legacy" in r.getMessage().lower() for r in notices)
    assert any("~/.kama/.env" in r.getMessage() for r in notices)


# ---------------------------------------------------------------------------
# Test G：No secret leakage
# ---------------------------------------------------------------------------


def test_loader_logs_do_not_leak_secret(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """日志只允许出现来源与路径，不得出现密钥值。"""
    source_root = _make_source_root(tmp_path / "repo", f"ANTHROPIC_API_KEY={SECRET_CANARY}\n")

    with caplog.at_level("DEBUG"):
        source = load_runtime_environment(
            home=tmp_path / "no-home", source_root=source_root, legacy_enabled=True
        )

    assert SECRET_CANARY not in caplog.text
    assert SECRET_CANARY not in repr(source)
    assert _env("ANTHROPIC_API_KEY") == SECRET_CANARY  # 确认文件确实被读取了
    assert source.source == "legacy"


def test_source_metadata_carries_no_values(tmp_path: Path) -> None:
    """来源对象只承载来源标识与路径，结构上不具备泄漏密钥的通道。"""
    explicit = tmp_path / ".env"
    explicit.write_text(f"ANTHROPIC_API_KEY={SECRET_CANARY}\n", encoding="utf-8")

    source = resolve_runtime_env_source(env_file=explicit)

    assert set(type(source).__dataclass_fields__) == {"source", "path"}
    assert SECRET_CANARY not in repr(source)


def test_missing_explicit_file_error_does_not_echo_contents(tmp_path: Path) -> None:
    """显式文件缺失的报错信息只包含路径，不含任何文件内容。"""
    missing = tmp_path / "missing.env"

    with pytest.raises(SystemExit) as excinfo:
        resolve_runtime_env_source(env_file=missing)

    assert SECRET_CANARY not in str(excinfo.value)


# ---------------------------------------------------------------------------
# 回归护栏：凭据加载必须集中在 config_loader，不得散落成第二处来源
# ---------------------------------------------------------------------------

# 唯一允许直接调用 load_dotenv 的模块（运行时配置解析器本体）
_ALLOWED_DOTENV_MODULE = Path("src") / "kama_claude" / "core" / "config_loader.py"

# 扫描范围：生产代码与 eval 脚手架。test 自身需要构造 dotenv 场景，不在扫描内。
_DOTENV_SCAN_SCOPES = ("src", "evals")


# 推导仓库根（tests/unit/xxx.py → parents[2]）
def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def test_dotenv_loading_is_centralised_in_config_loader() -> None:
    """除 config_loader 外，src/ 与 evals/ 不得再出现任何 load_dotenv 调用。

    这是本次迁移的回归护栏。历史上 evals/kama_eval 有自己的
    ``load_dotenv(_PROJECT_ROOT / ".env")`` 与裸 ``load_dotenv()``：
    前者把 Provider 凭据重新绑回项目目录，后者按 cwd 向上搜索——
    两条都绕过了统一解析器，等于让「凭据来源」重新分裂成多份。
    只要这条断言在，凭据来源就只有一个入口。
    """
    root = _repo_root()
    offenders: list[str] = []

    for scope in _DOTENV_SCAN_SCOPES:
        for path in sorted((root / scope).rglob("*.py")):
            rel = path.relative_to(root)
            if rel == _ALLOWED_DOTENV_MODULE:
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue  # 注释里提到 load_dotenv 不构成调用
                if "load_dotenv(" in stripped or "import load_dotenv" in stripped:
                    offenders.append(f"{rel}:{lineno}: {stripped}")

    assert offenders == [], (
        "凭据加载必须集中在 core/config_loader.py，发现越界调用：\n" + "\n".join(offenders)
    )
