"""
Skill 发现与渲染器。

职责：加载内置和用户 Skill Markdown，将斜杠命令转为运行约束。
架构位置：位于 Agent 扩展编排层，为主执行循环提供角色、计划、委派或提示词能力。
主要流程：扫描目录、用 pyyaml 解析前置元数据，按名称解析 Skill，并将用户参数填入提示词模板。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)


@dataclass
class Skill:
    """保存一个斜杠 Skill 的元数据、提示词模板和工具限制。"""

    name: str
    description: str
    system_prompt_template: str
    allowed_tools: list[str] = field(default_factory=list)


_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


# 解析 Markdown skill 文件：frontmatter 交给 pyyaml（支持全部 YAML 语法），正文为提示词模板
def _parse_skill_file(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    name = path.stem
    description = ""
    allowed_tools: list[str] = []
    body = text

    m = _FRONTMATTER_RE.match(text)
    if m:
        body = text[m.end():]
        data = yaml.safe_load(m.group(1))
        if not isinstance(data, dict):
            raise ValueError(f"skill frontmatter must be a YAML mapping: {path}")
        name = str(data.get("name") or path.stem).strip()
        description = str(data.get("description") or "").strip()
        raw_tools = data.get("allowed_tools") or []
        if isinstance(raw_tools, str):
            raw_tools = [raw_tools]
        allowed_tools = [str(t).strip() for t in raw_tools if str(t).strip()]

    return Skill(
        name=name,
        description=description,
        system_prompt_template=body.strip(),
        allowed_tools=allowed_tools,
    )


# 按三级优先级（项目本地 > 用户全局 > 内建）查找并解析 skill
class SkillLoader:
    """发现、解析并按名称提供内置或用户 Skill。"""

    _BUILTIN_DIR = Path(__file__).parent / "builtin"

    # 按优先级查找 skill 文件；未找到返回 None，解析失败打日志（不再静默消失）
    def resolve(self, name: str) -> Skill | None:
        for path in self._search_paths(name):
            if path.exists():
                try:
                    return _parse_skill_file(path)
                except Exception:
                    logger.warning("skill parse failed: %s", path, exc_info=True)
                    return None
        return None

    # 返回候选路径列表，同时支持扁平文件（name.md）和目录式（name/SKILL.md）两种格式
    def _search_paths(self, name: str) -> list[Path]:
        dirs = [
            Path(".kama/skills"),
            Path("~/.kama/skills").expanduser(),
            self._BUILTIN_DIR,
        ]
        paths: list[Path] = []
        for d in dirs:
            paths.append(d / f"{name}.md")
            paths.append(d / name / "SKILL.md")
        return paths

    # 列出所有可用 Skill 对象（含描述），项目本地覆盖同名内建
    def list_all_skills(self) -> list[Skill]:
        seen: dict[str, Skill] = {}
        for d in [
            self._BUILTIN_DIR,
            Path("~/.kama/skills").expanduser(),
            Path(".kama/skills"),
        ]:
            if d.exists():
                for f in sorted(d.glob("*.md")):
                    try:
                        skill = _parse_skill_file(f)
                        seen[skill.name] = skill
                    except Exception:
                        logger.warning("skill parse failed: %s", f, exc_info=True)
                for f in sorted(d.glob("*/SKILL.md")):
                    try:
                        skill = _parse_skill_file(f)
                        seen[skill.name] = skill
                    except Exception:
                        logger.warning("skill parse failed: %s", f, exc_info=True)
        return list(seen.values())

    # 将 $ARGUMENTS 替换为用户传入的参数字符串
    def render_prompt(self, skill: Skill, arguments: str) -> str:
        return skill.system_prompt_template.replace("$ARGUMENTS", arguments)
