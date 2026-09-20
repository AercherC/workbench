"""旧业务 service，必须保持单参数调用行为。"""

from .repository import find_user


def display_name(user_id: str) -> str | None:
    """返回 active 用户名称，保留历史返回类型。"""

    user = find_user(user_id)
    return user.name if user is not None else None
