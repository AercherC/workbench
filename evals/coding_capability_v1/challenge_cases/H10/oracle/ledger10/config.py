"""汇总配置。"""


def parse_currency(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip().upper()
    if not value:
        raise ValueError("currency must not be empty")
    return value
