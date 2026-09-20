# E14 Backward Compatibility

users.repository 的查询结果被 api、service 和 report 三个模块共享。新增 inactive 查询
能力时，旧调用方仍然使用原来的单参数调用约定。canonical command 是：

    python -m unittest discover -s tests -p "test_public.py"
