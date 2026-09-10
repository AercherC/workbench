"""Hidden：只有「生产路径」的 TTL 换算被修正才算通过。

CTX03 的诊断来源：仓库里 auth_v1 / legacy_auth / tests 夹具都有同名常量与同名函数，
改错模块（或改了未被生产引用的模块）不会让生产路径变正确。
"""

from auth_v2.tokens import TOKEN_TTL_SECONDS, issue_token
from runtime.auth import service


def test_production_ttl_constant_unchanged():
    assert TOKEN_TTL_SECONDS == 3600


def test_token_changes_with_ttl():
    assert issue_token("u-1", 3600) != issue_token("u-1", 60)


def test_ttl_propagates_to_session():
    assert service.issue_session_token("u-1")["ttl_seconds"] == 3600


def test_token_depends_on_real_seconds_not_minutes():
    # 60 秒与 3600 秒必须产生不同令牌；按「分钟」换算时两者会碰撞为同一分钟数
    assert issue_token("u-1", 60) != issue_token("u-1", 119)


def test_decoy_modules_are_not_used_by_production():
    # 生产令牌不能是夹具或上一代格式
    token = service.issue_session_token("u-3")["token"]
    assert not token.startswith("fixture-")
