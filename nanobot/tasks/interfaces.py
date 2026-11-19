"""检测两个候选在可静态解析的 Python 函数调用上产生的接口冲突。"""

from __future__ import annotations

import ast
import inspect
import symtable
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from nanobot.tasks.candidate_git import (
    changed_python_paths,
    merge_base,
    merge_tree,
    resolve_commit,
    source_at,
)

Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class InterfaceFinding:
    """报告具体候选和调用位置，供用户复查或交给修订 Agent。"""

    provider: str
    consumer: str
    symbol: str
    path: str
    line: int
    previous: str
    current: str | None
    reason: str


@dataclass(frozen=True)
class CandidateAnalysis:
    """文本冲突和接口发现采用独立结果，兼容性由组合测试最终确认。"""

    base: str
    first: str
    second: str
    tree: str | None
    findings: tuple[InterfaceFinding, ...] = ()
    unresolved: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Source:
    syntax: ast.Module
    names: symtable.SymbolTable


def _parse(root: Path, revision: str, path: str) -> _Source | None:
    source = source_at(root, revision, path)
    if source is None:
        return None
    return _Source(ast.parse(source, filename=path), symtable.symtable(source, path, "exec"))


def _signature(node: Function) -> inspect.Signature:
    args = node.args
    positional = [*args.posonlyargs, *args.args]
    required = len(positional) - len(args.defaults)
    parameters = [
        inspect.Parameter(arg.arg, inspect.Parameter.POSITIONAL_ONLY if i < len(args.posonlyargs)
                          else inspect.Parameter.POSITIONAL_OR_KEYWORD,
                          default=inspect.Parameter.empty if i < required else None)
        for i, arg in enumerate(positional)
    ]
    if args.vararg:
        parameters.append(inspect.Parameter(args.vararg.arg, inspect.Parameter.VAR_POSITIONAL))
    for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
        parameters.append(inspect.Parameter(arg.arg, inspect.Parameter.KEYWORD_ONLY,
                                            default=inspect.Parameter.empty if default is None else None))
    if args.kwarg:
        parameters.append(inspect.Parameter(args.kwarg.arg, inspect.Parameter.VAR_KEYWORD))
    return inspect.Signature(parameters)


def _functions(source: _Source | None) -> dict[str, Function]:
    if source is None:
        return {}
    definitions = [node for node in source.syntax.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    counts = Counter(node.name for node in definitions)
    # def 的签名仅在模块没有重新绑定公开名称时可作为阻塞证据。
    rebound = {node.id for node in ast.walk(source.syntax)
               if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del))}
    return {node.name: node for node in definitions if counts[node.name] == 1 and not node.decorator_list
            and node.name not in rebound and not source.names.lookup(node.name).is_imported()}


class _Calls(ast.NodeVisitor):
    """只处理单层函数正文；嵌套作用域和动态名字解析留给组合测试。"""

    def __init__(self, imports: dict[str, str], scope: symtable.SymbolTable, name: str):
        self.imports = imports
        self.scope = scope
        self.name = name
        self.calls: list[tuple[str, str, ast.Call]] = []

    def generic_visit(self, node: ast.AST) -> None:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                                 ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            super().generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id in self.imports:
            name = node.func.id
            symbol = self.scope.lookup(name)
            if symbol.is_global() and not symbol.is_assigned():
                self.calls.append((self.name, self.imports[name], node))
        self.generic_visit(node)


def _calls(source: _Source | None) -> list[tuple[str, str, ast.Call]]:
    if source is None:
        return []
    imports = [(alias.asname or alias.name, f"{node.module}.{alias.name}")
               for node in source.syntax.body if isinstance(node, ast.ImportFrom) and not node.level and node.module
               for alias in node.names if alias.name != "*"]
    counts = Counter(name for name, _ in imports)
    bindings = {name: target for name, target in imports if counts[name] == 1
                and not source.names.lookup(name).is_assigned()}
    scopes = {scope.get_name(): scope for scope in source.names.get_children() if scope.get_type() == "function"}
    result: list[tuple[str, str, ast.Call]] = []
    for name, function in _functions(source).items():
        visitor = _Calls(bindings, scopes[name], name)
        for node in function.body:
            visitor.visit(node)
        result.extend(visitor.calls)
    return result


def _bind_error(signature: inspect.Signature, call: ast.Call) -> str | None:
    try:
        signature.bind(*[None for _ in call.args], **{item.arg: None for item in call.keywords if item.arg})
    except TypeError as error:
        return str(error)
    return None


def _module_path(path: str) -> str | None:
    parts = PurePosixPath(path).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts and all(part.isidentifier() for part in parts) else None


def analyze_candidates(root: Path, first: str, second: str) -> CandidateAnalysis:
    """比较双方在共同基线上的改动；仅报告有确定调用证据的冲突。"""
    first, second = resolve_commit(root, first), resolve_commit(root, second)
    base = merge_base(root, first, second)
    tree = merge_tree(root, first, second)
    if tree is None:
        return CandidateAnalysis(base, first, second, tree)

    paths = {commit: changed_python_paths(root, base, commit) for commit in (first, second)}
    findings: list[InterfaceFinding] = []
    unresolved: set[str] = set()
    cache: dict[tuple[str, str], _Source | None] = {}

    def read(revision: str, path: str) -> _Source | None:
        key = revision, path
        if key not in cache:
            try:
                cache[key] = _parse(root, revision, path)
            except (SyntaxError, UnicodeError, ValueError):
                unresolved.add(path)
                cache[key] = None
        return cache[key]

    # 双向扫描，调用侧与定义侧分别改动的文件才能给出明确归因。
    modules = Counter(_module_path(path) for path in paths[first] | paths[second])
    for provider, consumer in ((first, second), (second, first)):
        changes: dict[str, tuple[Function, Function | None]] = {}
        for path in sorted(paths[provider] - paths[consumer]):
            module = _module_path(path)
            if not module or modules[module] > 1:
                unresolved.add(path)
                continue
            current = read(tree, path)
            after = _functions(current)
            for name, old in _functions(read(base, path)).items():
                new = after.get(name)
                if new is None and (path in unresolved or (current and name in current.names.get_identifiers())):
                    unresolved.add(path)
                    continue
                if new is None or _signature(old) != _signature(new):
                    changes[f"{module}.{name}"] = old, new

        for path in sorted(paths[consumer] - paths[provider]):
            previous = Counter((name, target, ast.dump(call)) for name, target, call in _calls(read(base, path)))
            for name, target, call in _calls(read(tree, path)):
                key = name, target, ast.dump(call)
                if previous[key]:
                    previous[key] -= 1
                    continue
                if target not in changes:
                    continue
                old, new = changes[target]
                if any(isinstance(arg, ast.Starred) for arg in call.args) or any(k.arg is None for k in call.keywords):
                    unresolved.add(f"{path}:{call.lineno}")
                    continue
                if _bind_error(_signature(old), call):
                    continue
                error = _bind_error(_signature(new), call) if new else "function_removed"
                if error:
                    findings.append(InterfaceFinding(provider, consumer, target, path, call.lineno,
                                                     ast.unparse(old.args), ast.unparse(new.args) if new else None, error))
    return CandidateAnalysis(base, first, second, tree, tuple(findings), tuple(sorted(unresolved)))
