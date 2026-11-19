"""为旧客户端返回当前本地版本的更新状态。"""

from typing import Any

import nanobot
from nanobot.update_channel import read_update_channel


async def check_for_update() -> dict[str, Any]:
    """本地版本没有在线发布源，旧客户端仍能读取状态。"""
    selection = read_update_channel()
    return {
        "updateAvailable": None,
        "releaseStatus": {
            "channel": selection.channel,
            "revision": selection.revision,
            "currentVersion": nanobot.__version__,
            "state": "unsupported",
        },
    }
