"""报表模块中的另一个旧调用方。"""

from .repository import find_user


def render_user_line(user_id: str) -> str:
    """渲染历史报表行，不应因 repository 扩展而改变。"""

    user = find_user(user_id)
    return "missing" if user is None else f"{user.user_id}: {user.name}"
