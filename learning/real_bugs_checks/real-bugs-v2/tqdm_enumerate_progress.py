"""tqdm-1 的外部评分断言，临时注入候选副本且不进入 Agent 工作区。"""

from io import StringIO

from tqdm.contrib import tenumerate


def test_nonzero_start_keeps_progress_on_requested_stream():
    """同时观察非零起始索引和调用方指定输出流中的进度报告。"""
    output = StringIO()
    values = list(tenumerate(["a", "b", "c"], start=42, file=output, mininterval=0))

    assert values == [(42, "a"), (43, "b"), (44, "c")]
    assert output.getvalue()
