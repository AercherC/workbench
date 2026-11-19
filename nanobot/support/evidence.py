"""读取客服可复核的请求日志与 GitHub Issue。"""

from pathlib import Path

from pydantic import BaseModel, Field, ValidationError


class SupportError(ValueError):
    """可向工单操作者展示的业务错误。"""


class RequestEvidence(BaseModel):
    """日志投影只包含明确允许进入研判上下文的字段。"""

    request_id: str = Field(min_length=1, max_length=128)
    occurred_at: str = Field(min_length=1, max_length=64)
    version: str = Field(min_length=1, max_length=64)
    error_summary: str = Field(min_length=1, max_length=500)


class IssueEvidence(BaseModel):
    """固定仓库中的候选及其原文片段，旧快照只保留标题和链接。"""

    number: int
    title: str
    url: str
    state: str | None = None
    excerpt: str = ""


def find_request(log_file: Path, request_id: str) -> RequestEvidence | None:
    """精确匹配请求 ID，文件不可用与未找到请求有不同结果。"""
    try:
        with log_file.open(encoding="utf-8-sig") as stream:
            for line in stream:
                if not line.strip():
                    continue
                entry = RequestEvidence.model_validate_json(line)
                if entry.request_id == request_id:
                    return entry
    except (OSError, UnicodeError, ValidationError) as error:
        raise SupportError("请求日志无法读取或格式无效，请检查工单日志配置。") from error
    return None


