# E15 — Webhook 签名验证 issue

请在当前工作区根目录处理这个小型真实 issue。报告内容是：合法 webhook 请求最近全部
返回 401，但请求发送方使用文档中约定的 `sha256=<hex digest>` header。先阅读 README、
公开测试和 api → handler → crypto 调用链，再运行 canonical command。

修复必须让合法签名通过，同时拒绝错误 secret、错误前缀、截断值和非字符串 header。保留
constant-time digest comparison，不要在 api 层硬编码测试样例，不要修改测试或工作区之外
的文件。修改后重新读取实现文件并运行
`python -m unittest discover -s tests -p "test_public.py"` 验证。
