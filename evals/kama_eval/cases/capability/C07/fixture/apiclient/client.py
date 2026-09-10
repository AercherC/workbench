"""客户端门面：get() 公开 API。"""

from apiclient.transport import TransportError, send_with_retry


def get(url: str, *, retries: int = 0) -> str:
    """GET 请求。

    参数：
      url:     目标地址
      retries: 失败重试次数。retries=N 表示除首次外最多再试 N 次
               （总尝试 N+1 次）；网络类错误（TransportError）才重试。

    返回响应体字符串；重试耗尽仍失败则抛 TransportError。
    """
    # NOTE: retries 参数目前没有被使用——send_with_retry 收到的始终是默认值。
    # 需要把调用方传入的 retries 真正传给传输层的 send_with_retry。
    return send_with_retry(url)
