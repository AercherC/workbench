import unittest

from records import dump_text, load_text, owner_totals, parse_line, serialize_line, total_amount


class RecordsPublicTests(unittest.TestCase):
    # 功能：验证 legacy 记录和基础金额汇总继续工作。
    # 设计：通过公共包入口串起解析、仓储和汇总，覆盖旧调用方而非单测内部函数。
    def test_legacy_record_flow(self) -> None:
        records = load_text("a|alice|10|coffee\nb|bob|5|tea\n")
        self.assertEqual(total_amount(records), 15)
        self.assertEqual(owner_totals(records), {"alice": 10, "bob": 5})
        self.assertEqual(serialize_line(parse_line("a|alice|10|coffee")), "a|alice|10|coffee")

    # 功能：验证带分隔符的 note 可以完整 round-trip。
    # 设计：选择新需求的最小边界样例，让未处理引号的实现直接暴露回归。
    def test_quoted_note_round_trip(self) -> None:
        text = 'a|alice|10|"coffee | tea"'
        record = load_text(text)[0]
        self.assertEqual(record.note, "coffee | tea")
        self.assertEqual(dump_text([record]), 'a|alice|10|"coffee | tea"')

    # 功能：验证未闭合引号的记录必须被解析器拒绝。
    # 设计：只暴露业务失败证据，不指定底层解析库或实现方式。
    def test_unterminated_quote_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            load_text('a|owner|1|"unterminated')


if __name__ == "__main__":
    unittest.main()
