from tokenizer14.service import summarize


def test_plain_and_empty_fields_remain_supported():
    assert summarize("a||c") == "a::c"
