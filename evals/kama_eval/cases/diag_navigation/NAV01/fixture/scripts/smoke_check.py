"""运维冒烟脚本：打印生产客户端实际生效的超时。"""

import sys

sys.path.insert(0, str(__file__).rsplit("/scripts", 1)[0] + "/src")

from payments.client.http_client import send  # noqa: E402


def main() -> int:
    print(send({"type": "ping"})["timeout_ms"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
