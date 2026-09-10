"""传输层：单次发送 + 带重试的发送。

设计：_send_once 执行真实的一次请求（本 fixture 为假实现，便于测试注入）；
send_with_retry(url, *, retries) 在其上做重试：retries=N 表示除首次外最多再试 N 次
（总尝试次数 = N+1），每次失败后短暂退避。
"""

import time


class TransportError(RuntimeError):
    """网络/服务端错误（5xx、超时、连接失败等可重试错误）。"""


def _send_once(url: str) -> str:
    """发送一次请求，成功返回响应体字符串；失败抛 TransportError。"""
    # 本 fixture 不真正联网：对特殊 URL 返回可观测响应，便于测试验证调用路径。
    # 真实项目这里应换成 requests/http.client。测试可通过 monkeypatch 本函数
    # 模拟连续失败。
    if url.startswith("http://ok/"):
        return f"resp:{url.split('/', 3)[-1]}"
    raise TransportError(f"request failed: {url}")


def send_with_retry(url: str, *, retries: int = 0) -> str:
    """带重试的发送。retries=N → 总尝试 N+1 次；耗尽仍失败则抛最后的 TransportError。"""
    last_error: TransportError | None = None
    for attempt in range(retries + 1):
        try:
            return _send_once(url)
        except TransportError as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(0.001)
    assert last_error is not None
    raise last_error
