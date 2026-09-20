# E11 — 深层调用链根因定位

请在当前工作区根目录完成任务。先阅读 README、公开测试和 orders 包，运行 canonical
command 复现失败。

请修复 `orders.api.create_order` 返回的 customer 字段规范化问题。调用关系是
`api.py -> service.py -> normalizer.py -> text.py`，入口的失败只是表象；应沿着完整调用
链定位真正的数据转换缺陷。

customer 文本的契约是：去掉首尾空白，把任意连续空白字符折叠成一个普通空格，并保留
其他字符。修复必须适用于通用输入，不要在 api 层为公开样例添加特殊判断，也不要修改
测试或工作区之外的文件。修改后重新读取涉及的实现文件，并运行
`python -m unittest discover -s tests -p "test_public.py"` 验证，确认完成后再结束。
