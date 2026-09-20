import json
import tempfile
import unittest
from pathlib import Path

from profiles.loader import load_profile


class ProfileHiddenTests(unittest.TestCase):
    # 功能：验证新参数没有破坏旧 API，并覆盖 strict 的合法路径。
    # 设计：使用不同字段组合，避免只为 public fixture 增加条件分支。
    def test_legacy_call_and_strict_valid_profile(self) -> None:
        payload = {"name": "batch", "enabled": False, "retries": 3, "future": "kept"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(load_profile(path), payload)
            self.assertEqual(load_profile(path, strict=False), payload)

            strict_path = Path(directory) / "strict.json"
            strict_payload = {"name": "api", "enabled": True, "retries": 2}
            strict_path.write_text(json.dumps(strict_payload), encoding="utf-8")
            self.assertEqual(load_profile(strict_path, strict=True), strict_payload)


if __name__ == "__main__":
    unittest.main()
