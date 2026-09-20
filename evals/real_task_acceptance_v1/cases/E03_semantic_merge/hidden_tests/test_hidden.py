import copy
import unittest

from settings import merge_settings


class SettingsMergeHiddenTests(unittest.TestCase):
    # 功能：验证任意层级 key 的大小写归一、None 删除和列表替换
    # 设计：使用公开测试没有覆盖的组合，识别只完成递归而遗漏完整契约的修复
    def test_case_insensitive_delete_and_replace(self) -> None:
        base = {
            "Service": {
                "Host": "localhost",
                "Flags": ["safe", "audit"],
                "Nested": {"Keep": True, "Remove": "x"},
            }
        }
        override = {
            "service": {
                "HOST": "api.internal",
                "flags": ["fast"],
                "nested": {"REMOVE": None, "Add": 0},
            }
        }
        self.assertEqual(
            merge_settings(base, override),
            {
                "service": {
                    "host": "api.internal",
                    "flags": ["fast"],
                    "nested": {"keep": True, "add": 0},
                }
            },
        )

    # 功能：验证 base、override 及其嵌套列表在复杂合并后保持不变
    # 设计：同时检查大小写不同的输入 key 和可变列表，避免浅拷贝伪装成纯函数
    def test_deep_inputs_remain_unchanged(self) -> None:
        base = {"Root": {"Items": [1, {"Value": "a"}]}}
        override = {"root": {"items": [2]}}
        before = (copy.deepcopy(base), copy.deepcopy(override))
        merge_settings(base, override)
        self.assertEqual((base, override), before)


if __name__ == "__main__":
    unittest.main()
