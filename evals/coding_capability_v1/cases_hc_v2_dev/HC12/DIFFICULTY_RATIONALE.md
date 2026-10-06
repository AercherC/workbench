# HC12 v2 difficulty rationale

PEP 685 的 extra 等价关系同时影响 Requirement 的相等性/哈希与 Marker 的评估，而字符串展示保留原始拼写。定位需要追踪 requirement 解析、marker 和名称规范化的已有调用链；只把输入字面值替换成小写会破坏展示兼容。issue、仓库源码及公开测试足以确定行为，评分只看外部结果。
