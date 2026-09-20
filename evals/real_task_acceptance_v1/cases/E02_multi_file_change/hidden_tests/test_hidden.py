import unittest

from deadline_app.cli import build_config
from deadline_app.config import AppConfig
from deadline_app.runtime import run_with_timeout


class TimeoutHiddenTests(unittest.TestCase):
    # 功能：验证任意正浮点 timeout 被完整转发且不破坏 retries
    # 设计：使用不同于公开测试的值与结果，防止只硬编码 1.25 或 1.0
    def test_config_propagation_and_existing_field(self) -> None:
        config = build_config(["--retries", "7", "--timeout", "0.25"])
        self.assertEqual(config, AppConfig(retries=7, timeout=0.25))

    # 功能：验证未超时返回结果、超时抛错以及零/负值被拒绝
    # 设计：用注入时钟覆盖两个 runtime 分支，并让 parser 负责输入约束
    def test_runtime_edges_and_positive_validation(self) -> None:
        fast_ticks = iter([20.0, 20.24])
        self.assertEqual(
            run_with_timeout(lambda: "ok", AppConfig(timeout=0.25), clock=lambda: next(fast_ticks)),
            "ok",
        )
        late_ticks = iter([30.0, 30.26])
        with self.assertRaises(TimeoutError):
            run_with_timeout(
                lambda: "late",
                AppConfig(timeout=0.25),
                clock=lambda: next(late_ticks),
            )
        for raw in ("0", "-0.5"):
            with self.assertRaises(SystemExit):
                build_config(["--timeout", raw])


if __name__ == "__main__":
    unittest.main()
