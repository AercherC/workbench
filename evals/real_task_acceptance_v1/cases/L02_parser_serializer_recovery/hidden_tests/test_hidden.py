import unittest

from records import dump_text, load_text, owner_totals, parse_line
from records.service import export_records, import_records


class RecordsHiddenTests(unittest.TestCase):
    # 功能：验证双引号、分隔符、legacy 格式和导出顺序的兼容契约。
    # 设计：同时经过 parser、repository 和 service 三条现有调用路径，避免局部修复掩盖回归。
    def test_full_round_trip_and_compatibility(self) -> None:
        source = 'a|zoe|10|"tea | ""special"""\nb|amy|5|plain\n'
        records = import_records(source)
        self.assertEqual(records[0].note, 'tea | "special"')
        self.assertEqual(export_records(records), source.rstrip("\n"))
        self.assertEqual(dump_text(records), export_records(records))
        self.assertEqual(owner_totals(records), {"amy": 5, "zoe": 10})
        self.assertEqual(parse_line("legacy|owner|0|old"), records[1].__class__("legacy", "owner", 0, "old"))

    # 功能：验证坏记录不会被静默忽略，并且公开异常类型稳定。
    # 设计：覆盖字段数量、金额和必填文本边界，区分业务失败与收集/导入错误。
    def test_invalid_records_raise_value_error(self) -> None:
        for text in (
            "a|owner|1",
            "a|owner|-1|bad",
            "a|owner|not-int|bad",
            "|owner|1|bad",
            "a||1|bad",
            'a|owner|1|"unterminated',
        ):
            with self.assertRaises(ValueError):
                load_text(text)


if __name__ == "__main__":
    unittest.main()
