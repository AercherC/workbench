"""从可信本地 Git 仓库读取固定提交，避免读取候选工作区的可变文件。"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path


def git_result(root: Path, *args: str, input_bytes: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    """执行调用方预设的 Git 操作，保留退出状态供合并和交付判断。"""
    return subprocess.run(["git", "-C", str(root), *args], input=input_bytes, capture_output=True)


def git(root: Path, *args: str, input_bytes: bytes | None = None) -> bytes:
    """读取 Git 操作的原始字节，路径和源码由各自的入口解码。"""
    result = git_result(root, *args, input_bytes=input_bytes)
    result.check_returncode()
    return result.stdout


def resolve_commit(root: Path, revision: str) -> str:
    """将用户给的分支名或对象名解析为不可变的提交身份。"""
    return git(root, "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}").decode().strip()


def merge_base(root: Path, first: str, second: str) -> str:
    """接口归因需要唯一的共同基线；复杂历史交由 Git 集成流程处理。"""
    bases = git(root, "merge-base", "--all", first, second).decode().splitlines()
    if len(bases) != 1:
        raise ValueError("Candidate analysis requires a unique merge base.")
    return bases[0]


def merge_tree(root: Path, first: str, second: str) -> str | None:
    """返回实际可合并的树；文本冲突只返回 None，Git 故障单独传播。"""
    result = git_result(root, "merge-tree", "--write-tree", first, second)
    if result.returncode == 1:
        return None
    result.check_returncode()
    return result.stdout.decode().strip()


def changed_python_paths(root: Path, base: str, commit: str) -> set[str]:
    """将重命名视为删除和新增，保留接口旧路径。"""
    raw = git(root, "diff", "--name-only", "--no-renames", "-z", base, commit, "--", "*.py")
    return {name.decode() for name in raw.split(b"\0") if name}


def source_at(root: Path, commit: str, path: str) -> bytes | None:
    """只分析跟踪的普通源码；缺失或链接不能当作可解析模块。"""
    record = git(root, "ls-tree", "-z", commit, "--", f":(literal){path}")
    if not record:
        return None
    header, _, _ = record.partition(b"\t")
    mode, _, oid = header.split()
    if mode not in {b"100644", b"100755"}:
        return None
    return git(root, "cat-file", "blob", oid.decode())


def project_tree(root: Path, tree: str, destination: Path) -> dict[Path, bytes]:
    """将交付树投影成验证目录；不能完整投影的树不得进入验证。"""
    materials: dict[Path, bytes] = {}
    for record in git(root, "ls-tree", "-rz", tree).split(b"\0"):
        if not record:
            continue
        header, _, raw_path = record.partition(b"\t")
        mode, _, oid = header.split()
        name = raw_path.decode()
        path = Path(name)
        target = destination / path
        if (mode not in {b"100644", b"100755"} or path.anchor or ".." in path.parts
                or path.as_posix() != name or (os.name == "nt" and ":" in name)
                or any(part.lower() in {".git", ".nanobot", ".env", "credentials", "secrets"} for part in path.parts)
                or path.suffix.lower() in {".pem", ".key"} or not target.resolve().is_relative_to(destination)
                or target.exists()):
            raise ValueError("The integration tree contains a path unsupported for local verification.")
        target.parent.mkdir(parents=True, exist_ok=True)
        data = git(root, "cat-file", "blob", oid.decode())
        target.write_bytes(data)
        target.chmod(int(mode, 8) & 0o777)
        materials[path] = data
    return materials


def commit_tree(root: Path, tree: str, base: str, identifier: str, *, merge_parent: str | None = None) -> str:
    """把固定树和父提交封装为独立对象，当前工作区及引用不受影响。"""
    parents = ["-p", base]
    if merge_parent is not None:
        parents.extend(["-p", merge_parent])
    return git(root, "-c", "user.name=Continuum", "-c", "user.email=continuum@localhost",
               "commit-tree", tree, *parents,
               "-m", f"Continuum delivery {identifier}").decode().strip()


def revised_tree(root: Path, tree: str, updates: dict[Path, bytes]) -> str:
    """用临时 Git 索引替换已授权的源码，不读取验证目录中的其他产物。"""
    with tempfile.TemporaryDirectory() as temporary:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(temporary) / "index")}

        def index(*args: str, data: bytes | None = None) -> bytes:
            return subprocess.check_output(["git", "-C", str(root), *args], env=env, input=data,
                                           stderr=subprocess.PIPE)

        index("read-tree", tree)
        for path, content in updates.items():
            name = path.as_posix()
            record = git(root, "ls-tree", "-z", tree, "--", f":(literal){name}")
            mode = record.split(b" ", 1)[0]
            oid = git(root, "hash-object", "-w", "--stdin", input_bytes=content).strip()
            index("update-index", "-z", "--index-info",
                  data=mode + b" " + oid + b"\t" + name.encode() + b"\0")
        return index("write-tree").decode().strip()
