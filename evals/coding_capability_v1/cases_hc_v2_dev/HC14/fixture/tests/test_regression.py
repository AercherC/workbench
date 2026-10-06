from retry12.config import parse


def test_legacy_defaults_are_preserved():
    config = parse({})
    assert config.max_attempts == 3
    assert config.base_delay == 1.0
