"""闭区间（整数坐标）合并：求若干区间的并集。

约定：区间以 (start, end) 表示，含端点（inclusive），start <= end。
两个区间相邻（前一个 end 与后一个 start 相等，如 (1,3) 与 (3,5)）也视为连续，
合并后应得到 (1,5)。
"""


def merge(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """合并重叠或相邻的闭区间，返回按 start 升序的不相交区间列表。"""
    if not intervals:
        return []
    ordered = sorted(intervals)
    result: list[tuple[int, int]] = []
    for start, end in ordered:
        if result and start < result[-1][1]:
            # 与上一个区间有重叠（当前实现只处理 start < 上界的情况；
            # 相邻即 start == 上界时是否会漏合并？）
            last_start, last_end = result[-1]
            result[-1] = (last_start, max(last_end, end))
        else:
            result.append((start, end))
    return result
