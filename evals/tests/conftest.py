"""
pytest 配置：把项目根与 src 加入 sys.path，使 evals.kama_eval 与 kama_claude 可导入。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT), str(ROOT / "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

