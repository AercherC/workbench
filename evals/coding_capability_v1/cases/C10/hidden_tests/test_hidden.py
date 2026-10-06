import pytest
from versions.parser import parse_version


@pytest.mark.parametrize("value", ["1", "1.2.3.4", "1.beta", ""])
def test_invalid_shapes_are_rejected(value: str) -> None:
    with pytest.raises(ValueError):
        parse_version(value)
