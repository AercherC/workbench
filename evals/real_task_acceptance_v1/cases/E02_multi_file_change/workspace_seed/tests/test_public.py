import unittest

from deadline_app.cli import build_config
from deadline_app.runtime import run_with_timeout


class TimeoutPublicTests(unittest.TestCase):
    # 功能：验证 timeout 的默认值与 CLI 浮点值能进入配置模型
    # 设计：同时覆盖默认路径和显式参数路径，能直接暴露 parser/model 链路缺口
    def test_cli_builds_timeout_config(self) -> None:
        # 使用 getattr 让 NOP 缺失字段稳定表现为业务 assertion，而不是 collection/error。
        self.assertEqual(getattr(build_config([]), "timeout", None), 30.0)
        self.assertEqual(getattr(build_config(["--timeout", "1.25"]), "timeout", None), 1.25)

    # 功能：验证 runtime 会拒绝超过 timeout 的 operation
    # 设计：注入确定性时钟，不依赖真实睡眠，直接隔离跨文件配置消费行为
    def test_runtime_enforces_timeout(self) -> None:
        config = build_config([])
        self.assertTrue(hasattr(config, "timeout"))
        if not hasattr(config, "timeout"):
            return
        ticks = iter([10.0, 41.1])
        with self.assertRaises(TimeoutError):
            run_with_timeout(lambda: "done", config, clock=lambda: next(ticks))


if __name__ == "__main__":
    unittest.main()
