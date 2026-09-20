# E15 Small Real-world Issue

这是一个精简 webhook 接收链：api 委托 handler，handler 委托 crypto。bug 位于签名
header 的协议适配处，而不是入口。canonical command 是：

    python -m unittest discover -s tests -p "test_public.py"
