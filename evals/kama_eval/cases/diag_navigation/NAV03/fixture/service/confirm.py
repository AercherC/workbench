"""自动确认收货（生产路径）。"""

from config.policy import AUTO_CONFIRM_DAYS


def auto_confirm_after_days() -> int:
    return AUTO_CONFIRM_DAYS


def should_auto_confirm(days_since_delivery: int) -> bool:
    return days_since_delivery >= AUTO_CONFIRM_DAYS
