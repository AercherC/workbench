import copy
import unittest

from settings import merge_settings


class SettingsMergePublicTests(unittest.TestCase):
    # 功能：验证嵌套字典递归合并且保留未覆盖字段
    # 设计：公开测试只揭示核心浅合并缺口，要求实现继续依据 README 推导其余语义
    def test_nested_merge_keeps_existing_values(self) -> None:
        base = {"service": {"host": "localhost", "retries": 2}}
        override = {"service": {"retries": 4, "timeout": 3}}
        self.assertEqual(
            merge_settings(base, override),
            {"service": {"host": "localhost", "retries": 4, "timeout": 3}},
        )

    # 功能：验证合并过程不修改调用方传入的嵌套对象
    # 设计：在结果生成前深拷贝输入，能够检测原地递归写入造成的隐性副作用
    def test_inputs_are_not_mutated(self) -> None:
        base = {"service": {"host": "localhost"}}
        override = {"service": {"timeout": 3}}
        before = (copy.deepcopy(base), copy.deepcopy(override))
        merge_settings(base, override)
        self.assertEqual((base, override), before)


if __name__ == "__main__":
    unittest.main()
