import json
import tempfile
import unittest
from pathlib import Path

from profiles.loader import load_profile


class ProfilePublicTests(unittest.TestCase):
    # 功能：验证新增 strict=True 会拒绝未声明字段。
    # 设计：公开测试只暴露新参数的核心行为，旧调用由 hidden test 覆盖。
    def test_strict_rejects_unknown_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            path.write_text(
                json.dumps({"name": "demo", "enabled": True, "owner": "ops"}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_profile(path, strict=True)


if __name__ == "__main__":
    unittest.main()
