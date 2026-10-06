from .model import RetryConfig


def delays(config: RetryConfig) -> list[float]:
    return [
        min(config.base_delay * config.multiplier**index, config.max_delay)
        for index in range(config.max_attempts - 1)
    ]
