# E13 Deterministic Recovery

这是一个小型 CSV record parser issue。初始实现能处理默认逗号和引号，但忽略了调用方
传入的 delimiter。公开 suite 先暴露新分隔符需求，再保留 quoted-field 回归约束；失败
来自真实 parser 语义，不注入随机工具故障。

canonical command：

    python -m unittest discover -s tests -p "test_public.py"
