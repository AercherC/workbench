"""生产客户端。"""

from config.defaults import REQUEST_TIMEOUT


class Client:
    """保存调用超时配置。"""

    def __init__(self, timeout: int | None = None) -> None:
        self.timeout = REQUEST_TIMEOUT if timeout is None else timeout
