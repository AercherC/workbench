"""
运行时配置来源解析。

职责：在 daemon 启动的最早阶段决定「可信的 Provider / 运行时 dotenv 文件」，
      并按固定优先级加载，保证 Provider 身份与连接配置不随进程 cwd 漂移。
架构位置：位于 Core 核心运行层，先于 KamaConfig 实例化与 Provider 构造执行。
主要流程：resolve（只做路径判定，无副作用）→ load（加载且不覆盖真实进程环境）
          → 返回仅含来源标识与路径的非敏感 metadata。

参考实现的设计取舍：
- Pi Coding Agent：显式区分 cwd（项目/工作目录）与 agentDir（全局运行配置），
  认证与全局设置存放在 agentDir，而不是要求当前项目目录存在认证文件。
- OpenCode：全局配置（provider / model / 用户级运行偏好）与项目配置分层，
  项目目录不决定 daemon 能否连上 LLM。
- Aider：保留「显式 env 文件」能力是对的，但不应让任意 workspace 的 .env
  静默覆盖真实环境变量，否则项目可以改变 Agent 的 Provider endpoint / credentials。

安全边界（本模块的核心不变量）：
    workspace 是数据与代码输入，不是可信的运行时凭据来源。
    本模块从不读取当前工作目录（cwd）下的 .env。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# 显式指定运行时 dotenv 的环境变量名
ENV_FILE_VAR = "KAMA_ENV_FILE"

# 全局用户级运行时配置的固定位置
GLOBAL_KAMA_DIR = Path(".kama")
GLOBAL_ENV_FILENAME = ".env"

# 判定「应用源码根」的可信标志：必须同时存在，避免误命中普通项目
_SOURCE_ROOT_MARKERS: tuple[Path, ...] = (Path("pyproject.toml"), Path("src") / "kama_claude")

SOURCE_EXPLICIT = "explicit"
SOURCE_GLOBAL = "global"
SOURCE_LEGACY = "legacy"
SOURCE_NONE = "none"


@dataclass(frozen=True)
class RuntimeConfigSource:
    """运行时 dotenv 的解析结果。

    刻意只承载来源标识与路径：既用于日志与测试断言，
    也保证任何调用方都无法从这个对象里读出密钥值。
    """

    source: str
    path: str | None = None

    @property
    def found(self) -> bool:
        return self.path is not None


# 从包自身位置（而非 cwd）向上找源码根：必须同时存在 pyproject.toml 与 src/kama_claude
def detect_source_root() -> Path | None:
    """推导应用源码根；判断依据是包自身所在路径，与进程 cwd 无关。"""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if all((parent / marker).exists() for marker in _SOURCE_ROOT_MARKERS):
            return parent
    return None


# 把显式配置路径规范化为绝对路径；相对路径按 shell 语义以 cwd 为基准（用户显式指定，不是隐式搜索）
def _normalize_explicit(raw: str | Path) -> Path:
    path = Path(raw).expanduser()
    return path if path.is_absolute() else path.resolve()


# 决定唯一可信的运行时 dotenv 来源：显式 > 全局 ~/.kama/.env > 源码根 legacy 兼容
def resolve_runtime_env_source(
    *,
    env_file: str | Path | None = None,
    home: Path | None = None,
    source_root: Path | None = None,
    legacy_enabled: bool = True,
) -> RuntimeConfigSource:
    """解析运行时 dotenv 来源，纯判定，不加载、不修改任何状态。

    Args:
        env_file: 显式配置源；None 时回落到 KAMA_ENV_FILE 环境变量。
        home: 用户主目录；None 时取 Path.home()。仅影响 ~/.kama/.env 的定位。
        source_root: 应用源码根；None 时自动从包位置推导。仅用于开发态 legacy 兼容。
        legacy_enabled: 是否允许开发态源码根 .env 兼容路径。

    Returns:
        RuntimeConfigSource：命中的来源与路径；都没有时 source="none"。

    Raises:
        SystemExit: 显式指定了配置文件但该文件不存在（给出明确诊断，且不读取其内容）。
    """
    explicit = env_file if env_file is not None else os.environ.get(ENV_FILE_VAR)
    if explicit:
        path = _normalize_explicit(explicit)
        if not path.is_file():
            raise SystemExit(
                f"Config error: {ENV_FILE_VAR} points to a missing file: {path}\n"
                f"Fix or unset {ENV_FILE_VAR} and retry."
            )
        return RuntimeConfigSource(source=SOURCE_EXPLICIT, path=str(path))

    base_home = Path.home() if home is None else home
    global_path = base_home / GLOBAL_KAMA_DIR / GLOBAL_ENV_FILENAME
    if global_path.is_file():
        return RuntimeConfigSource(source=SOURCE_GLOBAL, path=str(global_path))

    if legacy_enabled:
        root = detect_source_root() if source_root is None else source_root
        if root is not None:
            legacy_path = root / GLOBAL_ENV_FILENAME
            if legacy_path.is_file():
                return RuntimeConfigSource(source=SOURCE_LEGACY, path=str(legacy_path))

    return RuntimeConfigSource(source=SOURCE_NONE, path=None)


# 加载运行时 dotenv，且绝不覆盖已存在的真实进程环境变量
def load_runtime_environment(
    *,
    env_file: str | Path | None = None,
    home: Path | None = None,
    source_root: Path | None = None,
    legacy_enabled: bool = True,
) -> RuntimeConfigSource:
    """按 resolve 的结果加载一次运行时环境变量，返回非敏感来源信息。

    等高优先级来源（操作系统 / 启动脚本注入）始终胜出：dotenv 一律以 override=False 加载。
    任何情况下都不会读取当前工作目录下的 .env。
    """
    resolved = resolve_runtime_env_source(
        env_file=env_file,
        home=home,
        source_root=source_root,
        legacy_enabled=legacy_enabled,
    )

    if resolved.path is None:
        logger.info(
            "runtime config: no trusted dotenv source found; using process environment only"
        )
        return resolved

    # override=False：真实进程环境变量永不被文件里的值静默覆盖
    load_dotenv(resolved.path, override=False)

    if resolved.source == SOURCE_LEGACY:
        # 用 warning 而非 info：本函数先于 setup_logging() 执行，info 会被 lastResort 丢弃，
        # 迁移提示就形同虚设；warning 至少能落到 stderr / 启动日志里。
        logger.warning(
            "Using legacy KamaClaude source-root .env (%s). "
            "Consider migrating provider configuration to ~/.kama/.env.",
            resolved.path,
        )
    else:
        logger.info("runtime config source=%s path=%s", resolved.source, resolved.path)

    return resolved
