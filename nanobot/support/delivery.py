"""从已确认的工单版本交付 GitHub Issue，并处理结果未知的提交。"""

import asyncio
import os

from nanobot.support.cases import SupportCases
from nanobot.support.github import GitHubIssues, GitHubRejectedError, GitHubUncertainError


async def confirm_issue(cases: SupportCases, case_id: str, revision: int) -> str:
    """可信命令调用确认入口，GitHub 写操作使用冻结内容。"""
    token = os.environ.get("NANOBOT_SUPPORT_GITHUB_TOKEN", "").strip()
    delivery = await asyncio.to_thread(cases.confirm, case_id, revision, publish=bool(token))
    label = f"工单 {case_id} 的第 {revision} 版"
    if delivery is None:
        return f"{label}已确认。确认记录已保存在本地。"

    github = GitHubIssues(cases.repository, token)
    number = delivery.issue_number
    # 已发布的工单直接复用本地回执，让用户知道本次没有再次创建。
    if number is not None:
        return f"{label}已提交过。Issue #{number}\n{github.url(number)}"

    pending = f"{label}的 GitHub 写入结果待确认。请稍后用同一确认命令核对。"
    if delivery.state == "reconcile":
        if not token:
            return f"{pending} 请先配置 GitHub 写回凭据。"
        number = await github.find_created(case_id)
    else:
        try:
            number = await github.create(delivery.preview.title, delivery.preview.body)
        except GitHubRejectedError:
            await asyncio.to_thread(cases.settle_delivery, delivery, None)
            raise
        except GitHubUncertainError:
            return pending
    if number is None:
        return pending
    await asyncio.to_thread(cases.settle_delivery, delivery, number)
    return f"{label}已提交到 GitHub。Issue #{number}\n{github.url(number)}"
