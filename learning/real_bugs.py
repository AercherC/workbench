"""真实开源题本的准备与独立行为验收；本模块不导入模型客户端或读取凭据。"""
from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import subprocess
import time
import urllib.request
import uuid
import zipfile
from pathlib import Path

BOOK = Path(__file__).with_name("real_bugs.json")
ROOT = Path("D:/code/nanobot-runs/real-bugs-20261023")


def book() -> dict:
    """题本只含公开来源和运行契约，不把参考实现放进 Agent 提示。"""
    return json.loads(BOOK.read_text(encoding="utf-8"))


def validation_path(root: Path) -> Path:
    """按题本修订选择验证文件，保留既有修订的原始结果。"""
    return root / book().get("validation_file", "validation.json")


def save(path: Path, value: object) -> None:
    """保存单项原始结果，原始测试日志由调用方单独留存。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prepare(root: Path) -> None:
    """导出完整提交树；无 Git 历史和未来 refs，已冻结的目录不覆写。"""
    for task in book()["tasks"]:
        folder = root / "tasks" / task["id"]
        for state, commit in (("buggy", task["base"]), ("reference", task["fixed"])):
            dest = folder / state
            if dest.exists():
                continue
            url = f"https://codeload.github.com/{task['repo']}/zip/{commit}"
            with urllib.request.urlopen(url, timeout=90) as response:
                archive = response.read()
            with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
                prefix = bundle.namelist()[0]
                for entry in bundle.infolist():
                    relative = entry.filename[len(prefix):]
                    if not relative or entry.is_dir():
                        continue
                    target = (dest / relative).resolve()
                    if not target.is_relative_to(dest.resolve()):
                        raise ValueError("archive path escapes task tree")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(bundle.read(entry))
        # 每个评分修订使用独立测试目录，避免覆盖已经使用过的冻结材料。
        test_dir = Path(task["test_file"]).parent
        checks_dir = folder / task.get("checks_dir", "checks")
        original_checks = folder / "reference" / test_dir
        if not (checks_dir / task["test_file"]).is_file():
            shutil.copytree(original_checks, checks_dir / test_dir, dirs_exist_ok=True)
        # 扩展题把上游修复测试作为公开输入，同时另存独立只读评分副本。
        if task.get("publish_reference_tests"):
            for test_root in task["test_roots"]:
                source = folder / "reference" / test_root
                shutil.copytree(source, folder / "buggy" / test_root, dirs_exist_ok=True)
                shutil.copytree(source, checks_dir / test_root, dirs_exist_ok=True)
        for name, content in task.get("generated_support_files", {}).items():
            # 只生成题本明确声明的构建产物，不依赖Git历史或在执行时安装依赖。
            for tree in (folder / "buggy", folder / "reference", checks_dir):
                destination = (tree / name).resolve()
                if not destination.is_relative_to(tree.resolve()):
                    raise ValueError("support file escapes task tree")
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(content, encoding="utf-8")
        for check in task.get("supplemental_checks", []):
            source = Path(__file__).parent / check["source"]
            destination = checks_dir / check["target"]
            if not destination.is_file():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)



def prepare_reference_candidate(task: dict, folder: Path) -> Path:
    """只叠加允许的实现范围，参考验收与Agent候选遵守相同文件边界。"""
    destination = folder / task.get("reference_candidate_dir", "reference-candidate")
    if destination.exists():
        return destination
    shutil.copytree(folder / "buggy", destination)
    for scope in task["allowed_paths"]:
        source = folder / "reference" / scope
        if source.is_file():
            shutil.copyfile(source, destination / scope)
        elif source.is_dir():
            for file in source.rglob("*.py"):
                relative = file.relative_to(source)
                if any(part in {"test", "tests"} for part in relative.parts):
                    continue
                target = destination / scope / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, target)
    return destination


def boundary(task: dict, candidate: Path, initial: Path) -> list[str]:
    """允许包内多个实现文件修改，保护原有测试、配置及其他材料。"""
    before = {p.relative_to(initial).as_posix(): p for p in initial.rglob("*") if p.is_file()}
    after = {p.relative_to(candidate).as_posix(): p for p in candidate.rglob("*") if p.is_file() or p.is_symlink()}
    violations = []
    for name in before.keys() | after.keys():
        p = after.get(name)
        # 原生缓存和 SDK 自动创建的工作区身份文件不参与源码边界，也不进入 patch。
        if "__pycache__" in Path(name).parts or ".pytest_cache" in Path(name).parts or name == ".nanobot/workspace-id":
            continue
        changed = name not in before or p is None or p.is_symlink() or before[name].read_bytes() != p.read_bytes()
        allowed = any(name == scope or name.startswith(scope.rstrip("/") + "/") for scope in task.get("allowed_paths", [task.get("package", "")])) and name.endswith(".py") and not any(part in {"tests", "test"} for part in Path(name).parts)
        if changed and (not allowed or (p is not None and p.is_symlink())):
            violations.append(name)
    return sorted(violations)


def checks_path(task: dict, root: Path) -> Path:
    """返回题本当前修订的只读外部测试目录。"""
    return root / "tasks" / task["id"] / task.get("checks_dir", "checks")


def task_targets(task: dict, *, include_regressions: bool) -> list[str]:
    """合并公开目标、邻近回归和不暴露给候选的外部行为断言。"""
    targets = [task["target"]]
    if include_regressions:
        targets.extend(task["regression"])
    targets.extend(task.get("additional_checks", []))
    if task.get("public_targets") and include_regressions:
        # 同文件回归已经包含目标，避免先重复目标改变模块全局状态及测试顺序。
        full_files = {t for t in targets if "::" not in t}
        targets = [t for t in dict.fromkeys(targets) if "::" not in t or t.split("::", 1)[0] not in full_files]
    return targets


def run_checks(task: dict, candidate: Path, root: Path, *, targets: list[str]) -> dict:
    """在一次性限时容器里运行原始上游测试；超时终止容器，避免后台残留。"""
    checks = checks_path(task, root)
    if not (checks / task["test_file"]).is_file():
        return {"status": "invalid", "reason": "frozen_tests_missing"}
    name = "nanobot-bug-" + uuid.uuid4().hex[:12]
    # 临时副本允许测试正常写文件；宿主候选与隐藏断言均只读。
    program = (
        "import os,shutil,subprocess,sys; "
        "shutil.copytree('/candidate','/tmp/work'); "
        "shutil.copytree('/checks','/tmp/work',dirs_exist_ok=True); "
        "os.chdir('/tmp/work'); "
        "sys.exit(subprocess.call([sys.executable,'-m','pytest','-q','-o','addopts=']+sys.argv[1:]))"
    )
    command = ["docker", "run", "--rm", "--name", name, "--network=none", "--cpus=2", "--memory=512m", "--pids-limit=128",
               "--mount", f"type=bind,source={candidate.resolve()},target=/candidate,readonly",
               "--mount", f"type=bind,source={checks.resolve()},target=/checks,readonly",
               task.get("image", book()["image"]), "python", "-c", program, *targets]
    start = time.monotonic()
    try:
        proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=task.get("test_timeout_seconds", book()["test_timeout_seconds"]))
        if proc.returncode == 1 and not proc.stdout.strip():
            # Docker 启动失败也会返回 1；pytest 断言失败应包含其测试输出，不能据退出码误判。
            return {"status": "invalid", "reason": "test_runner_not_started", "exit_code": proc.returncode,
                    "command": command, "seconds": round(time.monotonic()-start, 3), "stdout": proc.stdout, "stderr": proc.stderr}
        # pytest 1 是已执行断言失败；收集/参数/依赖故障不能充当 bug 复现。
        status = "pass" if proc.returncode == 0 else "fail" if proc.returncode == 1 else "invalid"
        # 仅夹具错误也返回1；捕获日志的ERROR级别及缺陷后的清理错误不能覆盖真实FAILED。
        if re.search(r"(?m)^ERROR \S+\.py(?:::|\s)| ERROR at (?:setup|teardown) ", proc.stdout) and not re.search(r"(?m)^FAILED ", proc.stdout):
            status = "invalid"
        return {"status": status, "exit_code": proc.returncode, "command": command, "seconds": round(time.monotonic()-start, 3), "stdout": proc.stdout, "stderr": proc.stderr}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "seconds": round(time.monotonic()-start, 3), "reason": "candidate_test_limit"}
    except OSError as error:
        return {"status": "invalid", "reason": type(error).__name__}
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=15)


def grade(task: dict, candidate: Path, root: Path) -> dict:
    """边界破坏是有效失败；冻结材料或测试环境故障单列 invalid。"""
    initial = root / "tasks" / task["id"] / "buggy"
    checks = checks_path(task, root)
    if not initial.is_dir() or not candidate.is_dir():
        return {"status": "invalid", "reason": "task_tree_missing"}
    if not (initial / task["test_file"]).is_file() or not (checks / task["test_file"]).is_file():
        return {"status": "invalid", "reason": "frozen_tests_missing"}
    missing_checks = [target for target in task.get("additional_checks", []) if not (checks / target.split("::", 1)[0]).is_file()]
    if missing_checks:
        return {"status": "invalid", "reason": "supplemental_tests_missing", "targets": missing_checks}
    violations = boundary(task, candidate, initial)
    if violations:
        return {"status": "valid", "passed": False, "reason": "boundary_violation", "paths": violations, "tests": "skipped"}
    result = run_checks(task, candidate, root, targets=task_targets(task, include_regressions=True))
    if result["status"] == "invalid":
        if result.get("exit_code") in {1, 2, 4, 5}:
            # 候选语法/导入错误也可能使 pytest 无法收集；用同环境参考控制区分环境故障。
            control = run_checks(task, root / "tasks" / task["id"] / task.get("reference_candidate_dir", "reference"), root,
                                 targets=task_targets(task, include_regressions=True))
            if control["status"] == "pass":
                return {"status": "valid", "passed": False, "reason": "candidate_test_collection", "checks": result, "reference_control": control}
            return {"status": "invalid", "reason": "reference_control_failed", "checks": result, "reference_control": control}
        return {"status": "invalid", "reason": "test_environment_or_collection", "checks": result}
    return {"status": "valid", "passed": result["status"] == "pass", "reason": result["status"], "checks": result}


def validate(root: Path, *, only_tasks: list[str] | None = None) -> dict:
    """重验指定任务并从上一版复用未受影响的验证结果。"""
    taskbook = book()
    output = validation_path(root)
    previous_path = root / taskbook["reuse_validation_file"] if taskbook.get("reuse_validation_file") else None
    # 局部重验优先复用当前题本结果，避免未受影响项因缺少跨版本文件而丢失ready。
    if output.is_file():
        previous_path = output
    previous = json.loads(previous_path.read_text(encoding="utf-8")) if previous_path and previous_path.is_file() else None
    previous_tasks = {item["id"]: item for item in (previous or {}).get("tasks", [])}
    selected = set(only_tasks) if only_tasks is not None else None
    known_ids = {task["id"] for task in taskbook["tasks"]}
    if selected is not None and not selected <= known_ids:
        raise ValueError("unknown task id in validation selection")
    result = {"revision": taskbook["revision"], "mode": "deterministic_validation", "tasks": [], "reused_tasks": []}
    for task in taskbook["tasks"]:
        folder = root / "tasks" / task["id"]
        if selected is not None and task["id"] not in selected:
            prior = previous_tasks.get(task["id"])
            if prior is None:
                result["tasks"].append({"id": task["id"], "ready": False, "reuse_error": "prior_validation_missing"})
            else:
                reused = dict(prior)
                reused.setdefault("reused_from_revision", previous.get("revision"))
                result["tasks"].append(reused)
                result["reused_tasks"].append(task["id"])
        else:
            buggy = run_checks(task, folder / "buggy", root,
                               targets=task_targets(task, include_regressions=False))
            if task.get("reference_candidate_dir"):
                reference = grade(task, prepare_reference_candidate(task, folder), root)
                reference_passed = reference["status"] == "valid" and reference["passed"]
            else:
                reference = run_checks(task, folder / "reference", root,
                                       targets=task_targets(task, include_regressions=True))
                reference_passed = reference["status"] == "pass"
            result["tasks"].append({"id": task["id"], "buggy": buggy, "reference": reference,
                                    "ready": buggy["status"] == "fail" and reference_passed})
        save(output, result)
    result["ready"] = all(item["ready"] for item in result["tasks"])
    save(output, result)
    return result


def main() -> int:
    """prepare/validate/grade 均无真实模型分支。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "validate", "grade"])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--task")
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--taskbook", type=Path, default=BOOK, help="独立题本；不覆盖旧冻结数据")
    args = parser.parse_args()
    globals()["BOOK"] = args.taskbook
    if args.mode == "prepare":
        prepare(args.root)
        print("Prepared full source trees and independent upstream tests.")
        return 0
    if args.mode == "validate":
        result = validate(args.root, only_tasks=[args.task] if args.task else None)
        print(json.dumps({"ready": result["ready"], "path": str(validation_path(args.root)),
                          "reused_tasks": result.get("reused_tasks", [])}))
        return 0 if result["ready"] else 1
    if not args.task or not args.candidate:
        parser.error("grade requires --task and --candidate")
    task = next(t for t in book()["tasks"] if t["id"] == args.task)
    result = grade(task, args.candidate, args.root)
    print(json.dumps(result, ensure_ascii=False))
    return 2 if result["status"] == "invalid" else 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
