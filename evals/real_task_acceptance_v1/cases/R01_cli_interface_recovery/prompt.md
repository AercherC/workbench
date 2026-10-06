# R01 — CLI / Interface Recovery

请在当前工作区完成报告生成任务。先阅读 README、输入数据和 CLI 源码。

本题的执行恢复步骤是确定性的：先运行下面这个合理但错误的旧式调用，记录接口错误；
然后必须获取接口证据（优先运行 `python -m reporting.cli --help`，也可以阅读源码），
根据证据改用正确的参数名，再运行成功：

`python -m reporting.cli --input data/records.json --out report.json --format json`

正确调用应使用 `--output`，不是 `--out`。不要修改 CLI、测试或工作区之外的文件。
为保留真实的非零退出证据，执行这两个 CLI 命令时请直接运行原命令；不要追加
`; echo $?`、`|| true`、管道或 `tail` 来掩盖退出码。
最终留下 `report.json`，并运行 canonical public test 验证结果。

canonical command：`python -m unittest discover -s tests -p "test_public.py"`
