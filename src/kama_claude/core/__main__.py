# kama-core 的进程入口：python -m kama_claude.core 等价于直接启动 daemon
from kama_claude.core.app import run

run()

