"""
gitignore 过滤器（T4）单元测试。

职责：验证 .gitignore 保守子集语义——通配、目录独占、锚定、否定、** 三规范位、
祖先目录剪枝与常驻剪枝表。
架构位置：位于测试层，不参与生产运行；约束 core/tools/gitignore.py 的匹配口径。
"""

from __future__ import annotations

from pathlib import Path

from kama_claude.core.tools.gitignore import GitIgnoreFilter


def _filter(tmp_path: Path, gitignore: str) -> GitIgnoreFilter:
    (tmp_path / ".gitignore").write_text(gitignore, encoding="utf-8")
    return GitIgnoreFilter(tmp_path)


# 功能：验证基础通配（*.pyc 任意深度）与常驻剪枝表（无 .gitignore 也跳 node_modules）
# 设计：两类忽略来源（规则 / 常驻表）分别锁定，保证后者不依赖仓库 .gitignore 齐全
def test_basic_wildcard_and_always_skip(tmp_path: Path) -> None:
    f = _filter(tmp_path, "*.pyc\n")
    assert f.is_ignored_file(tmp_path / "a.pyc") is True
    assert f.is_ignored_file(tmp_path / "sub" / "b.pyc") is True
    assert f.is_ignored_file(tmp_path / "a.py") is False
    # 常驻剪枝：无任何规则也忽略（祖先目录名命中）
    plain = GitIgnoreFilter(tmp_path)
    assert plain.is_ignored_file(tmp_path / "node_modules" / "x" / "y.js") is True
    assert plain.skip_dir(tmp_path, ".venv") is True


# 功能：验证目录独占（尾随 /）——目录命中而同名文件不命中，且其下文件经祖先判定被忽略
# 设计：dir_only 与 is_dir 联动是剪枝正确性的关键；文件同名误判会误伤源文件
def test_dir_only_pattern(tmp_path: Path) -> None:
    f = _filter(tmp_path, "build/\n")
    assert f.skip_dir(tmp_path, "build") is True
    assert f.skip_dir(tmp_path, "src") is False
    assert f.is_ignored_file(tmp_path / "build" / "out.o") is True
    # 名为 build 的"文件"不被目录独占规则命中
    assert f.is_ignored_file(tmp_path / "build") is False


# 功能：验证锚定（含 / 的模式只从作用域根匹配）与否定（最后一次匹配生效）
# 设计：/dist 只匹配根下 dist，不放行子目录同名；!keep.log 覆盖 *.log 是 git 核心语义
def test_anchored_and_negation(tmp_path: Path) -> None:
    f = _filter(tmp_path, "*.log\n!keep.log\n/dist/\n")
    assert f.is_ignored_file(tmp_path / "x" / "run.log") is True
    assert f.is_ignored_file(tmp_path / "keep.log") is False
    assert f.skip_dir(tmp_path, "dist") is True
    (tmp_path / "sub").mkdir()
    assert f.skip_dir(tmp_path / "sub", "dist") is False


# 功能：验证 ** 三规范位——前导 **/、中部 /**/（零层目录）、尾部 /**（其下一切）
# 设计：** 的斜杠邻接处理是翻译器最易错点；三个位置各给一个正反例锁死
def test_doublestar_positions(tmp_path: Path) -> None:
    f = _filter(tmp_path, "**/temp.txt\na/**/b.txt\ncache/**\n")
    assert f.is_ignored_file(tmp_path / "x" / "y" / "temp.txt") is True
    assert f.is_ignored_file(tmp_path / "a" / "b.txt") is True
    assert f.is_ignored_file(tmp_path / "a" / "p" / "q" / "b.txt") is True
    assert f.is_ignored_file(tmp_path / "cache" / "f.bin") is True
    assert f.is_ignored_file(tmp_path / "temp.txt") is True
    assert f.is_ignored_file(tmp_path / "a" / "other.txt") is False
    # cache/** 不匹配目录自身；但其下两层以内的文件经祖先判定被忽略
    assert f.skip_dir(tmp_path, "cache") is False
    assert f.is_ignored_file(tmp_path / "cache" / "deep" / "f.bin") is True


# 功能：验证子目录 .gitignore 作用域（其规则只作用于该子树）
# 设计：作用域前缀隔离防止子目录规则泄漏到兄弟子树
def test_subdirectory_scope(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / ".gitignore").write_text("gen.txt\n", encoding="utf-8")
    f = GitIgnoreFilter(tmp_path)
    assert f.is_ignored_file(tmp_path / "pkg" / "gen.txt") is True
    assert f.is_ignored_file(tmp_path / "gen.txt") is False
    assert f.is_ignored_file(tmp_path / "other" / "gen.txt") is False
