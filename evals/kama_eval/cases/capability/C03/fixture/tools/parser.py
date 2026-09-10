"""CSV 行解析：把一行文本解析为 (key, value)。

健壮性要求：对空行/缺逗号/非数字等数据质量问题，应返回 None（跳过），
而不是抛异常中断整个处理流程。
"""


def parse_line(line: str) -> tuple[str, float] | None:
    """把 `name,value` 形式的一行解析为 (name, value float)。

    返回 None 表示该行无法解析（空内容、缺少逗号、value 不是数字），调用方应跳过。
    注意：目前遇到缺逗号或非数字 value 时直接抛 ValueError，会让整个统计中断——
    这是 bug，正确的行为是返回 None 继续处理后续行。
    """
    line = line.strip()
    if not line:
        return None
    name, raw = line.split(",", 1)
    return name.strip(), float(raw.strip())
