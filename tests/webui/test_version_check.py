"""旧客户端可读取本地发布状态。"""

import pytest

from nanobot.webui import version_check


@pytest.mark.asyncio
async def test_local_build_has_no_online_update_source(monkeypatch):
    monkeypatch.setattr(version_check.nanobot, "__version__", "0.3.5")

    result = await version_check.check_for_update()

    assert result["updateAvailable"] is None
    assert result["releaseStatus"]["currentVersion"] == "0.3.5"
    assert result["releaseStatus"]["state"] == "unsupported"
