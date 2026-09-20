# E11 Deep Root Cause

订单创建 API 经过四层调用后才得到 customer 文本。README 只标出调用链，完整行为由
公开测试、相邻 helper 与函数注释共同表达。canonical command 是：

    python -m unittest discover -s tests -p "test_public.py"
