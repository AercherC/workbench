from .model import RetryConfig


def delays(config: RetryConfig) -> list[float]:
    return [config.base_delay] * config.max_attempts
