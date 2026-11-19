"""生成研发工单预览，确认时复用已经冻结的标题和正文。"""

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from nanobot.support.evidence import RequestEvidence, SupportError


class IssueDraftFields(BaseModel):
    """模型填写研发交接字段，日志证据由工单服务追加。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=160)
    actual_behavior: str = Field(min_length=1, max_length=1000)
    expected_behavior: str = Field(min_length=1, max_length=1000)
    reproduction: str = Field(min_length=1, max_length=1500)
    open_questions: str = Field(default="", max_length=1000)

    @classmethod
    def parse(cls, value: dict[str, object] | None) -> "IssueDraftFields":
        """起草工具在业务边界校验结构和必填字段。"""
        try:
            return cls.model_validate(value)
        except ValidationError as error:
            raise SupportError("请填写工单标题、实际行为、预期行为和复现步骤。") from error

    def body(self, request: RequestEvidence) -> str:
        """使用已保存的请求记录，避免让模型复述日志字段。"""
        return "\n\n".join((
            f"## 实际行为\n{self.actual_behavior}",
            f"## 预期行为\n{self.expected_behavior}",
            f"## 复现步骤\n{self.reproduction}",
            f"## 请求证据\n请求 ID：{request.request_id}\n发生时间：{request.occurred_at}\n"
            f"版本：{request.version}\n日志摘要：{request.error_summary}",
            f"## 待确认信息\n{self.open_questions or '暂无'}",
        ))
