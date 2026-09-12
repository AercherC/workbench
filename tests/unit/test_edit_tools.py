"""
编辑工具链单元测试（P0：edit + 读状态注册表 + glob/grep）。

职责：约束 edit 的精确匹配/唯一性/stale-read 折中口径、write_file 的盲写拦截、
read/write/edit 的指纹联动，以及 glob/grep 的检索行为与语义/权限归类。
架构位置：位于测试层，不参与生产运行。
主要流程：在 tmp_path 造文件场景，直接调用工具 invoke，断言 ToolResult 内容与磁盘字节。
"""

from __future__ import annotations

from pathlib import Path

from kama_claude.core.actions.semantics import (
    ActionKind,
    WorkspaceEffect,
    profile_action,
)
from kama_claude.core.permissions.policy import PermissionDecision, evaluate
from kama_claude.core.tools.builtin.edit import EditTool
from kama_claude.core.tools.builtin.glob import GlobTool
from kama_claude.core.tools.builtin.grep import GrepTool
from kama_claude.core.tools.builtin.read_file import ReadFileTool
from kama_claude.core.tools.builtin.write_file import WriteFileTool
from kama_claude.core.tools.file_state import FileStateRegistry

# --- helpers -----------------------------------------------------------------


# 构造共享同一读状态注册表的文件工具组，模拟 runner 的装配方式
def _tools(tmp_path: Path) -> tuple[ReadFileTool, WriteFileTool, EditTool, GlobTool, GrepTool]:
    file_state = FileStateRegistry()
    return (
        ReadFileTool(tmp_path, file_state),
        WriteFileTool(tmp_path, file_state),
        EditTool(tmp_path, file_state),
        GlobTool(tmp_path),
        GrepTool(tmp_path),
    )


# --- edit：精确匹配与唯一性 ----------------------------------------------------


# 功能：验证 read 后 edit 可以完成唯一精确替换并落盘
# 设计：read → edit → read 回读三步闭环，确认替换结果与指纹刷新（后续 edit 不误报 stale）
async def test_edit_replaces_after_read(tmp_path: Path) -> None:
    read_tool, _write, edit_tool, _g, _gr = _tools(tmp_path)
    (tmp_path / "a.txt").write_text("hello world\n", encoding="utf-8")
    await read_tool.invoke({"path": "a.txt"})
    result = await edit_tool.invoke({"path": "a.txt", "old_string": "world", "new_string": "kama"})
    assert not result.is_error
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "hello kama\n"
    # 替换后指纹已刷新：再次 edit 同一文件不应报 stale
    again = await edit_tool.invoke({"path": "a.txt", "old_string": "hello", "new_string": "hi"})
    assert not again.is_error


# 功能：验证 old_string 查无此串时返回确定性错误
# 设计：错误文案必须能让模型自行修正（包含精确匹配要求），不静默成功
async def test_edit_not_found(tmp_path: Path) -> None:
    read_tool, _w, edit_tool, _g, _gr = _tools(tmp_path)
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    await read_tool.invoke({"path": "a.txt"})
    result = await edit_tool.invoke({"path": "a.txt", "old_string": "xyz", "new_string": "q"})
    assert result.is_error
    assert "not found" in result.content


# 功能：验证多处命中且未传 replace_all 时拒绝执行
# 设计：歧义必须变成可行动错误而非静默改第一处；文案指引加上下文或 replace_all
async def test_edit_ambiguous_requires_unique(tmp_path: Path) -> None:
    read_tool, _w, edit_tool, _g, _gr = _tools(tmp_path)
    (tmp_path / "a.txt").write_text("x\nx\n", encoding="utf-8")
    await read_tool.invoke({"path": "a.txt"})
    result = await edit_tool.invoke({"path": "a.txt", "old_string": "x", "new_string": "y"})
    assert result.is_error
    assert "2 matches" in result.content
    # replace_all 放行全部替换
    ok = await edit_tool.invoke(
        {"path": "a.txt", "old_string": "x", "new_string": "y", "replace_all": True}
    )
    assert not ok.is_error
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "y\ny\n"


# 功能：验证 old_string == new_string 时拒绝空操作
# 设计：防止模型用 edit 做无意义调用浪费一轮，错误文案指明两者相同
async def test_edit_rejects_identical_strings(tmp_path: Path) -> None:
    read_tool, _w, edit_tool, _g, _gr = _tools(tmp_path)
    (tmp_path / "a.txt").write_text("same\n", encoding="utf-8")
    await read_tool.invoke({"path": "a.txt"})
    result = await edit_tool.invoke({"path": "a.txt", "old_string": "same", "new_string": "same"})
    assert result.is_error
    assert "identical" in result.content


# 功能：验证文件不存在/目录/二进制三种路径异常均拒绝
# 设计：与 read_file 同口径的结构化错误，防止编辑器创建意外文件
async def test_edit_path_errors(tmp_path: Path) -> None:
    _r, _w, edit_tool, _g, _gr = _tools(tmp_path)
    (tmp_path / "sub").mkdir()
    (tmp_path / "bin.dat").write_bytes(b"\x00\x01\x02")
    missing = await edit_tool.invoke({"path": "nope.txt", "old_string": "a", "new_string": "b"})
    assert missing.is_error and "file not found" in missing.content
    directory = await edit_tool.invoke({"path": "sub", "old_string": "a", "new_string": "b"})
    assert directory.is_error and "not a file" in directory.content
    binary = await edit_tool.invoke({"path": "bin.dat", "old_string": "a", "new_string": "b"})
    assert binary.is_error and "binary" in binary.content


# 功能：验证 CRLF 文件上按 \n 书写的 old_string 仍可精确命中（行尾归一对回退）
# 设计：外部编辑器产物常为 CRLF；回退仍属精确匹配且 new_string 同步转 CRLF，保持文件风格
async def test_edit_crlf_fallback(tmp_path: Path) -> None:
    read_tool, _w, edit_tool, _g, _gr = _tools(tmp_path)
    (tmp_path / "crlf.txt").write_bytes(b"alpha\r\nbeta\r\n")
    await read_tool.invoke({"path": "crlf.txt"})
    result = await edit_tool.invoke(
        {"path": "crlf.txt", "old_string": "alpha\nbeta", "new_string": "ALPHA\nBETA"}
    )
    assert not result.is_error
    assert (tmp_path / "crlf.txt").read_bytes() == b"ALPHA\r\nBETA\r\n"


# --- 读状态联动（乐观并发） ----------------------------------------------------


# 功能：验证未读过的既有文件 edit 直接拒绝
# 设计：read-before-edit 是编辑安全的一半前提；错误文案指引先读
async def test_edit_requires_prior_read(tmp_path: Path) -> None:
    _r, _w, edit_tool, _g, _gr = _tools(tmp_path)
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    result = await edit_tool.invoke({"path": "a.txt", "old_string": "hello", "new_string": "hi"})
    assert result.is_error
    assert "has not been read yet" in result.content


# 功能：验证 read 之后外部进程改动文件，old_string 仍唯一命中时放行并附提示（CC v2.1.208 折中）
# 设计：折中的不变式是"替换相对当前磁盘版本无歧义"；提示必须让模型知道有外部改动
async def test_stale_edit_proceeds_when_still_unambiguous(tmp_path: Path) -> None:
    read_tool, _w, edit_tool, _g, _gr = _tools(tmp_path)
    target = tmp_path / "a.txt"
    target.write_text("hello world\n", encoding="utf-8")
    await read_tool.invoke({"path": "a.txt"})
    with open(target, "a", encoding="utf-8") as f:  # 外部改动：mtime+size 双变
        f.write("appended by user\n")
    result = await edit_tool.invoke({"path": "a.txt", "old_string": "hello", "new_string": "hi"})
    assert not result.is_error
    assert "modified since your last read" in result.content
    assert target.read_text(encoding="utf-8") == "hi world\nappended by user\n"


# 功能：验证 stale 且 old_string 在当前内容上查无此串时拒绝并要求重读
# 设计：模型认知里的文本已不存在时，唯一安全的动作是重读——严格拒绝防瞎改
async def test_stale_edit_refused_when_not_matchable(tmp_path: Path) -> None:
    read_tool, _w, edit_tool, _g, _gr = _tools(tmp_path)
    target = tmp_path / "a.txt"
    target.write_text("hello\n", encoding="utf-8")
    await read_tool.invoke({"path": "a.txt"})
    target.write_text("entirely different\n", encoding="utf-8")
    result = await edit_tool.invoke({"path": "a.txt", "old_string": "hello", "new_string": "hi"})
    assert result.is_error
    assert "modified since read" in result.content


# 功能：验证 write_file 覆盖既有文件前必须先读，新文件不受限
# 设计：盲写覆盖是 lost update 的直接来源；新文件无覆盖语义，无需读
async def test_write_requires_read_only_for_existing(tmp_path: Path) -> None:
    _r, write_tool, _e, _g, _gr = _tools(tmp_path)
    (tmp_path / "old.txt").write_text("v1\n", encoding="utf-8")
    blind = await write_tool.invoke({"path": "old.txt", "content": "v2\n"})
    assert blind.is_error and "has not been read yet" in blind.content
    fresh = await write_tool.invoke({"path": "new.txt", "content": "v1\n"})
    assert not fresh.is_error


# 功能：验证外部改动后 write 也被拦截（stale 口径对 write 严格于 edit 的折中）
# 设计：write 无歧义空间可利用，必须重读后整体重写
async def test_write_refused_when_stale(tmp_path: Path) -> None:
    read_tool, write_tool, _e, _g, _gr = _tools(tmp_path)
    target = tmp_path / "a.txt"
    target.write_text("v1\n", encoding="utf-8")
    await read_tool.invoke({"path": "a.txt"})
    with open(target, "a", encoding="utf-8") as f:
        f.write("external\n")
    result = await write_tool.invoke({"path": "a.txt", "content": "v2\n"})
    assert result.is_error and "modified since read" in result.content


# 功能：验证 write 成功后指纹刷新，本工具链内 edit 无需重复读
# 设计：模型写入的内容即其认知版本；拦截只针对"非本 run 产物"的盲写
async def test_write_records_fingerprint_for_edit(tmp_path: Path) -> None:
    _r, write_tool, edit_tool, _g, _gr = _tools(tmp_path)
    await write_tool.invoke({"path": "a.txt", "content": "one\ntwo\n"})
    result = await edit_tool.invoke({"path": "a.txt", "old_string": "two", "new_string": "2"})
    assert not result.is_error
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "one\n2\n"


# 功能：验证 write_file 落盘字节与给定内容逐字节一致（newline 翻译关闭）
# 设计：Windows 默认 text 模式会把 \n 写成 \r\n，直接破坏后续 edit 的精确匹配；此为回归钉
async def test_write_preserves_lf_bytes(tmp_path: Path) -> None:
    _r, write_tool, _e, _g, _gr = _tools(tmp_path)
    await write_tool.invoke({"path": "a.txt", "content": "a\nb\n"})
    assert (tmp_path / "a.txt").read_bytes() == b"a\nb\n"


# --- glob / grep --------------------------------------------------------------


# 功能：验证 glob 递归模式与相对路径输出
# 设计：** 跨层级命中 + as_posix 输出，保证跨平台一致的返回形态
async def test_glob_recursive(tmp_path: Path) -> None:
    _r, _w, _e, glob_tool, _gr = _tools(tmp_path)
    (tmp_path / "pkg" / "sub").mkdir(parents=True)
    (tmp_path / "pkg" / "sub" / "m.py").write_text("x=1\n", encoding="utf-8")
    (tmp_path / "pkg" / "n.md").write_text("doc\n", encoding="utf-8")
    result = await glob_tool.invoke({"pattern": "**/*.py"})
    assert not result.is_error
    assert result.content == "pkg/sub/m.py"
    empty = await glob_tool.invoke({"pattern": "**/*.rs"})
    assert "no files match" in empty.content


# 功能：验证 grep files_with_matches 与 content 两种输出模式
# 设计：默认模式只列文件；content 模式带 行号:原文，两种都是确定性排序
async def test_grep_output_modes(tmp_path: Path) -> None:
    _r, _w, _e, _g, grep_tool = _tools(tmp_path)
    (tmp_path / "a.py").write_text("FOO = 1\nbar = 2\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("foo(x)\n", encoding="utf-8")
    files = await grep_tool.invoke({"pattern": "foo", "case_insensitive": True})
    assert files.content == "a.py\nb.py"
    content = await grep_tool.invoke({"pattern": "foo", "output_mode": "content"})
    assert content.content == "b.py:1: foo(x)"
    numbered = await grep_tool.invoke(
        {"pattern": "bar", "output_mode": "content", "case_insensitive": False}
    )
    assert numbered.content == "a.py:2: bar = 2"


# 功能：验证 glob 文件名过滤与二进制/.git 跳过
# 设计：检索工具必须过滤二进制噪音和版本库内部文件，否则命中清单不可用
async def test_grep_filters(tmp_path: Path) -> None:
    _r, _w, _e, _g, grep_tool = _tools(tmp_path)
    (tmp_path / "a.py").write_text("needle\n", encoding="utf-8")
    (tmp_path / "a.md").write_text("needle\n", encoding="utf-8")
    (tmp_path / "bin.dat").write_bytes(b"\x00needle\x00")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "conf").write_text("needle\n", encoding="utf-8")
    only_py = await grep_tool.invoke({"pattern": "needle", "glob": "*.py"})
    assert only_py.content == "a.py"
    all_txt = await grep_tool.invoke({"pattern": "needle"})
    assert all_txt.content == "a.md\na.py"


# 功能：验证非法正则返回结构化错误而非抛异常
# 设计：正则来自模型输出，解析失败必须走 ToolResult 错误路径保持循环不断
async def test_grep_invalid_regex(tmp_path: Path) -> None:
    _r, _w, _e, _g, grep_tool = _tools(tmp_path)
    result = await grep_tool.invoke({"pattern": "([bad"})
    assert result.is_error and "invalid regex" in result.content


# --- 语义与权限归类 -------------------------------------------------------------


# 功能：验证 edit 归类为 WRITE/DEFINITE（进 mutate→verify 状态机与写后提醒链路）
# 设计：语义表是唯一权威；钉住归类防止未来误并入 READ 或 OTHER 破坏闭环判定
def test_semantics_classifies_edit_as_structured_write() -> None:
    sem = profile_action("edit", {})
    assert sem.kind is ActionKind.WRITE
    assert sem.workspace_effect is WorkspaceEffect.DEFINITE


# 功能：验证 glob/grep 归类为 READ/NONE（可入并行只读段、免审批）
# 设计：语义表 _READ_TOOLS 早已登记这两个名字，工具落地后必须与画像对齐
def test_semantics_classifies_glob_grep_as_read() -> None:
    for name in ("glob", "grep"):
        sem = profile_action(name, {})
        assert sem.kind is ActionKind.READ
        assert sem.workspace_effect is WorkspaceEffect.NONE


# 功能：验证权限默认值：glob/grep 放行、edit 与 write_file 同为 ASK
# 设计：未登记工具兜底 ASK 曾导致 task_* 全弹审批；新工具必须显式登记并钉住
def test_policies_for_new_tools() -> None:
    assert evaluate("glob", {}) is PermissionDecision.ALLOW
    assert evaluate("grep", {}) is PermissionDecision.ALLOW
    assert evaluate("edit", {}) is PermissionDecision.ASK


# --- read_file 分页（T4，CC 对齐） ---------------------------------------------


# 功能：验证默认读取返回行号前缀且超长文件在 2000 行处截断并附续读提示
# 设计：小文件完整返回（每行 "     N" + tab 前缀形态）；3000 行文件默认只回 2000 行、
# 尾部提示精确给出 offset 续读参数——上下文经济与可续读性同时钉住
async def test_read_file_pagination_numbered_and_capped(tmp_path: Path) -> None:
    r, _w, _e, _g, _gr = _tools(tmp_path)
    small = tmp_path / "small.txt"
    small.write_text("l1\nl2\n", encoding="utf-8")
    res = await r.invoke({"path": "small.txt"})
    assert res.content.splitlines()[0] == "     1\tl1"
    assert res.content.splitlines()[1] == "     2\tl2"

    big = tmp_path / "big.txt"
    big.write_text("\n".join(f"line{i}" for i in range(1, 3001)) + "\n", encoding="utf-8")
    page1 = await r.invoke({"path": "big.txt"})
    lines = page1.content.splitlines()
    assert len(lines) == 2001  # 2000 行内容 + 1 行续读提示
    assert lines[0] == "     1\tline1"
    assert lines[1999] == "  2000\tline2000"
    assert lines[2000].startswith("[showing lines 1-2000 of 3000")
    page2 = await r.invoke({"path": "big.txt", "offset": 2001})
    assert page2.content.splitlines()[0] == "  2001\tline2001"
    # 正好读到 EOF：无续读提示
    assert "showing lines" not in page2.content


# 功能：验证超长单行按 2000 字符截断并带标记，offset 越过 EOF 返回明确信息
# 设计：单行截断防止单行巨文件（minified js/锁文件）撑爆上下文；EOF 之外必须
# 结构化提示而非空串，避免模型把空结果误读为"文件为空"
async def test_read_file_line_truncation_and_eof(tmp_path: Path) -> None:
    r, _w, _e, _g, _gr = _tools(tmp_path)
    (tmp_path / "long_line.txt").write_text("x" * 3000 + "\n", encoding="utf-8")
    res = await r.invoke({"path": "long_line.txt"})
    line = res.content.splitlines()[0]
    assert len(line) < 2100 and line.endswith("…[line truncated]")

    (tmp_path / "tiny.txt").write_text("only\n", encoding="utf-8")
    past = await r.invoke({"path": "tiny.txt", "offset": 50})
    assert "past EOF" in past.content and "1 lines" in past.content


# --- grep/glob 尊重 .gitignore（T4） --------------------------------------------


# 功能：验证 grep 与 glob 都按 .gitignore 与常驻剪枝表过滤结果
# 设计：建 ignored.txt（规则忽略）、junk/（目录规则）、node_modules/（常驻剪枝）三层
# 形态，两工具必须同时滤掉三者而保留源文件——对齐 CC/ripgrep 的检索口径
async def test_glob_grep_respect_gitignore(tmp_path: Path) -> None:
    _r, _w, _e, glob_tool, grep_tool = _tools(tmp_path)
    (tmp_path / ".gitignore").write_text("ignored.txt\njunk/\n", encoding="utf-8")
    (tmp_path / "keep.txt").write_text("needle\n", encoding="utf-8")
    (tmp_path / "ignored.txt").write_text("needle\n", encoding="utf-8")
    (tmp_path / "junk").mkdir()
    (tmp_path / "junk" / "deep.txt").write_text("needle\n", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "dep.txt").write_text("needle\n", encoding="utf-8")

    hits = await grep_tool.invoke({"pattern": "needle"})
    assert hits.content == "keep.txt"
    listing = await glob_tool.invoke({"pattern": "**/*.txt"})
    assert listing.content == "keep.txt"
