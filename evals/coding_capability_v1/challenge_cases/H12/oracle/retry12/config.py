from .model import RetryConfig


def parse(payload: dict) -> RetryConfig:
    config = RetryConfig(
        max_attempts=int(payload.get("max_attempts", 3)),
        base_delay=float(payload.get("base_delay", 1)),
        multiplier=float(payload.get("multiplier", 2)),
        max_delay=float(payload.get("max_delay", 60)),
    )
    if (
        config.max_attempts < 1
        or config.base_delay <= 0
        or config.multiplier < 1
        or config.max_delay < config.base_delay
    ):
        raise ValueError("invalid retry configuration")
    return config
