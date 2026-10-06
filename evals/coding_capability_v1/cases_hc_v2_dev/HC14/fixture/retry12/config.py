from .model import RetryConfig


def parse(payload: dict) -> RetryConfig:
    return RetryConfig(
        max_attempts=int(payload.get("max_attempts", 3)),
        base_delay=float(payload.get("base_delay", 1)),
    )
