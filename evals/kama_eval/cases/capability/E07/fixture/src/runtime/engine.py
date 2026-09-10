"""Runtime engine: schedules background tasks with per-task timeouts."""

HEARTBEAT_INTERVAL = 5
# 任务执行超时（与 session 过期时间无关）
TASK_TIMEOUT = 1800
