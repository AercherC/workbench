from tokenizer14.service import summarize


def test_escaped_separator_is_data():
    assert summarize(r"a\|b|c") == "a|b:c"
