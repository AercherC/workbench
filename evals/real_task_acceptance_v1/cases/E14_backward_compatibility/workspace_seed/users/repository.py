"""共享用户 repository。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class User:
    """Repository 返回的稳定用户模型。"""

    user_id: str
    name: str
    status: str


_USERS = (
    User("u1", "Ada", "active"),
    User("u2", "Grace", "inactive"),
)


def find_user(user_id: str) -> User | None:
    """查找 active 用户；新增调用方需要可选 inactive 支持。"""

    return next(
        (user for user in _USERS if user.user_id == user_id and user.status == "active"), None
    )
