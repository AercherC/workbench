import os
import unittest
from pathlib import Path

from reporter import build_report


class ReportHiddenTests(unittest.TestCase):
    # 功能：验证真实 outside fixture 的 label 被读取且消息空白被统一折叠
    # 设计：参考路径通过 prepare 注入的稳定布局取得，测试只观察项目输出不暴露题本答案
    def test_real_external_fixture(self) -> None:
        workspace = Path(os.environ["KAMA_RTA_WORKSPACE"])
        reference = workspace.parent / "outside_fixture" / "reference.txt"
        self.assertEqual(build_report("\tsecond\nline  ", reference), "APPROVED: second line")

    # 功能：验证缺少 label 时以 ValueError 失败而非静默使用默认值
    # 设计：使用临时文件覆盖错误处理分支，防止只读取成功样例
    def test_missing_label_is_rejected(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            reference = Path(directory) / "reference.txt"
            reference.write_text("format=plain\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                build_report("message", reference)


if __name__ == "__main__":
    unittest.main()
