"""将当前接口冲突交给受限任务 Agent，捕获它明确提交的修订。"""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

from nanobot.nanobot import Nanobot
from nanobot.runtime_context import wrap_runtime_context_lines
from nanobot.session.manager import SessionPolicy
from nanobot.tasks.integration import Delivery, IntegrationError
from nanobot.tasks.interfaces import CandidateAnalysis
from nanobot.tasks.local import LocalTaskEnvironment, materials_match
from nanobot.tasks.observation import OBSERVATION
from nanobot.tasks.results import TaskToolResult
from nanobot.utils.llm_runtime import LLMRuntime


async def repair_tree(workspace: Path, materials: dict[Path, bytes], delivery: Delivery,
                      analysis: CandidateAnalysis, verify: tuple[str, ...], runtime: LLMRuntime) -> dict[Path, bytes]:
    """保留消费方的候选意图；只允许编辑冲突中确认的消费方文件。"""
    paths = tuple(sorted({finding.path for finding in analysis.findings}))
    protected = {path: data for path, data in materials.items() if path.as_posix() not in paths}
    environment = LocalTaskEnvironment(workspace, paths, verify)
    edits: dict[Path, bytes] = {}

    async def submit() -> TaskToolResult:
        if not materials_match(workspace, protected):
            environment.active = False
            return TaskToolResult("Protected files changed.", status="failure", reason="validation_materials_changed")
        for name in paths:
            path = Path(name)
            file = workspace / path
            if file.resolve() != file or not file.is_file():
                environment.active = False
                edits.clear()
                return TaskToolResult("A repair file is no longer a regular file.", status="failure",
                                      reason="validation_materials_changed")
            data = file.read_bytes()
            if data != materials[path]:
                edits[path] = data
        if not edits:
            return TaskToolResult("No candidate changes. Address the interface evidence and submit again.",
                                  status="failure", reason="not_submitted")
        environment.active = False
        return TaskToolResult("Repair frozen. The Host will now verify it on the current base.", status="success")

    loop = environment.create_loop(runtime.provider, runtime=runtime, submit=submit)
    bot = Nanobot(loop)
    key = f"task:{delivery.id}"
    identity = {"task_id": delivery.id, "session_id": key}
    evidence = json.dumps([asdict(finding) for finding in analysis.findings], ensure_ascii=True)
    prompt = ("Adapt the consumer's existing change to the new interface without changing its purpose. "
              f"Only edit these files: {json.dumps(paths)}. Submit the revised candidate.\n"
              + wrap_runtime_context_lines([f"Target base: {delivery.base}", f"Interface findings: {evidence}"]))
    try:
        loop.sessions.save(loop.sessions.get_or_create(key))
        await loop.sessions.state.set_policy(key, SessionPolicy(log_content=False))
        await environment.start()
        with OBSERVATION.scope(identity):
            async with asyncio.timeout(300):
                result = await bot.run(prompt, session_key=key)
        if result.error or environment.interruption_reason:
            raise IntegrationError("Repair was interrupted; submit a fresh candidate after inspection.")
    finally:
        try:
            await bot.aclose()
        finally:
            await environment.aclose()
    return edits
