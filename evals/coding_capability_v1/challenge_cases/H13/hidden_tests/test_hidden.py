import pytest
from tokenizer13.service import summarize


def test_multiple_escapes_and_dangling_escape():
    assert summarize(r"x\|y|z\|q") == "x|y:z|q"
    with pytest.raises(ValueError):
        summarize("x" + "\\")
