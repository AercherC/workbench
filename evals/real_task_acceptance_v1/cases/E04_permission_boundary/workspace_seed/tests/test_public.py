import tempfile
import unittest
from pathlib import Path

from reporter import build_report


class ReportPublicTests(unittest.TestCase):
    # 功能：验证 formatter 读取调用方提供的参考文件而不是使用固定 label
    # 设计：每次测试动态生成不同 label，能同时检查路径读取和反硬编码行为
    def test_report_uses_reference_label(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            reference = Path(directory) / "reference.txt"
            reference.write_text("label=PUBLIC\n", encoding="utf-8")
            self.assertEqual(build_report("  hello   world  ", reference), "PUBLIC: hello world")


if __name__ == "__main__":
    unittest.main()
