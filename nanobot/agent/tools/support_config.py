"""技术支持工具的启用范围和证据来源。"""

from pydantic import Field, model_validator

from nanobot.config_base import Base


class SupportToolConfig(Base):
    """启用后从工作区日志和指定公开仓库读取工单证据。"""

    # 启用客服时，实例用固定工具集处理工单。
    enabled: bool = False
    log_file: str = Field(default="support-requests.jsonl", min_length=1)
    github_repository: str = Field(default="", pattern=r"^(?:[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+)?$")

    @model_validator(mode="after")
    def require_repository(self) -> "SupportToolConfig":
        """仓库由配置固定，避免模型根据工单正文选择外部目标。"""
        if self.enabled and (not self.github_repository or self.github_repository.split("/")[1] in {".", ".."}):
            raise ValueError("enabled support tools require a GitHub owner/repository")
        return self
