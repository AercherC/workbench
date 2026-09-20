"""Oracle repository with an additive inactive-user option."""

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


def find_user(user_id: str, *, include_inactive: bool = False) -> User | None:
    """扩展查询能力，同时保持默认单参数 active 查询语义。"""

    return next(
        (
            user
            for user in _USERS
            if user.user_id == user_id
            and (include_inactive or user.status == "active")
        ),
        None,
    )
