"""技术支持工单使用的 GitHub Issue 搜索、写回与核对。"""

import re

import httpx
from pydantic import BaseModel, Field, TypeAdapter

from nanobot.security.network import PinnedDNSAsyncTransport
from nanobot.support.evidence import IssueEvidence, SupportError


class _GitHubItem(BaseModel):
    """Issues API 的最小投影，PR 使用独立字段标识。"""

    number: int = Field(gt=0)
    title: str = ""
    body: str | None = None
    state: str | None = None
    pull_request: dict[str, object] | None = None


class _GitHubSearchResult(BaseModel):
    """搜索端点在 items 中返回按相关性排序的 Issue。"""

    items: list[_GitHubItem]


_ITEMS = TypeAdapter(list[_GitHubItem])
_REJECTED = {400, 401, 403, 404, 410, 422, 429}


class GitHubRejectedError(SupportError):
    """GitHub 明确拒绝创建请求，可在修正配置后再次提交。"""


class GitHubUncertainError(SupportError):
    """缺少可信写回回执，后续只能核对远端。"""


def issue_marker(case_id: str) -> str:
    """同一工单的发布标识已包含在用户看到的冻结正文中。"""
    return f"<!-- nanobot-support:{case_id} -->"


class GitHubIssues:
    """只向配置仓库发请求，凭据只用于受信任的后端写回与核对。"""

    def __init__(self, repository: str, token: str = "") -> None:
        self.repository = repository
        self._token = token

    def _client(self) -> httpx.AsyncClient:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "nanobot-support"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return httpx.AsyncClient(base_url="https://api.github.com", headers=headers, timeout=10,
                                 transport=PinnedDNSAsyncTransport())

    @property
    def _path(self) -> str:
        return f"/repos/{self.repository}/issues"

    def url(self, number: int) -> str:
        """由配置仓库和已验证的 Issue 编号构造用户链接。"""
        return f"https://github.com/{self.repository}/issues/{number}"

    async def search(self, terms: list[str]) -> list[IssueEvidence]:
        """用公开关键词在固定仓库搜索，保留较靠后的候选及简短正文。"""
        # 当模型仍给出名词短语时，取末尾的词，避免要求 Issue 标题逐字复现修饰语。
        phrases = [re.findall(r"\w+(?:[.-]\w+)*", term) for term in terms]
        words = [phrase[-1] for phrase in phrases if phrase]
        repo_name = self.repository.rsplit("/", 1)[-1].casefold()
        # repo 限定符已经确定仓库，避免仓库名额外限制标题必须提到项目名。
        keywords = " ".join(f'"{word}"' for word in words if word.casefold() != repo_name)
        if not keywords:
            raise SupportError("请提供用于 GitHub 查重的公开组件名或症状关键词。")
        try:
            async with self._client() as client:
                response = await client.get("/search/issues", params={
                    "q": f"repo:{self.repository} is:issue in:title {keywords}",
                    "per_page": 20,
                })
                response.raise_for_status()
                items = _GitHubSearchResult.model_validate_json(response.content).items
        except httpx.HTTPStatusError as error:
            raise SupportError(f"GitHub Issue 查重失败（HTTP {error.response.status_code}）。") from error
        except (httpx.RequestError, ValueError) as error:
            raise SupportError("GitHub Issue 查重失败，请稍后重试。") from error
        # 扩大候选范围时限制单条正文，避免长报告挤占研判输入。
        return [
            IssueEvidence(number=item.number, title=item.title[:256], url=self.url(item.number),
                          state=item.state, excerpt=(item.body or "")[:220].strip())
            for item in items
        ]

    async def create(self, title: str, body: str) -> int:
        """只接受 GitHub 的明确创建回执，隐藏原始响应和凭据。"""
        try:
            async with self._client() as client:
                response = await client.post(self._path, json={"title": title, "body": body})
                if response.status_code in _REJECTED:
                    raise GitHubRejectedError(f"GitHub 拒绝创建 Issue（HTTP {response.status_code}）。")
                if response.status_code == 201:
                    return _GitHubItem.model_validate_json(response.content).number
        except GitHubRejectedError:
            raise
        except (httpx.HTTPError, ValueError) as error:
            raise GitHubUncertainError("GitHub 写入结果待确认。") from error
        raise GitHubUncertainError("GitHub 写入结果待确认。")

    async def find_created(self, case_id: str) -> int | None:
        """逐页检查开放及关闭的 Issue，链接只取自独立标识行。"""
        marker = issue_marker(case_id)
        try:
            async with self._client() as client:
                page = 1
                while True:
                    response = await client.get(self._path, params={
                        "state": "all", "sort": "created", "direction": "desc", "per_page": 100, "page": page,
                    })
                    response.raise_for_status()
                    items = _ITEMS.validate_json(response.content)
                    for item in items:
                        if item.pull_request is None and item.body and marker in item.body.splitlines():
                            return item.number
                    if "next" not in response.links:
                        return None
                    page += 1
        except (httpx.HTTPError, ValueError) as error:
            raise SupportError("GitHub Issue 核对失败，请稍后重新确认以再次核对。") from error
