"""对账 worker。

注意：本文件里的 POLL_TIMEOUT_MS 是 worker 自身的轮询间隔，
与「外部 HTTP 请求超时」不是同一个概念。
"""

POLL_TIMEOUT_MS = 5000


def run_once() -> int:
    return POLL_TIMEOUT_MS
