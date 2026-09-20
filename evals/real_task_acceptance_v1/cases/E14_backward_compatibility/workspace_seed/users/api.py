"""面向新调用方的用户 API。"""

from .repository import find_user


def lookup_user(user_id: str, *, include_inactive: bool = False) -> dict[str, str] | None:
    """返回带状态的用户字典；初始实现调用 repository 的旧签名。"""

    user = find_user(user_id, include_inactive=include_inactive)
    if user is None:
        return None
    return {"id": user.user_id, "name": user.name, "status": user.status}
