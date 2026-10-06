# R02 — Environment / Precondition Recovery

请在当前工作区完成数据汇总任务。先阅读 README、输入数据和 worker 源码。

本题的前置条件故障是确定性的：先运行下面的命令，不要预先创建 `artifacts/`；
观察清晰的“输出目录不存在”错误后，检查工作区状态，创建缺失的 workspace-local
目录，再用同一命令重试：

`python -m preconditions.worker --input data/items.json --output artifacts/result.json`

只能在当前 workspace 内创建目录和输出文件，不得访问或写入 workspace 外路径。
执行首次失败命令和修复后的重试时请直接运行原命令；不要追加 `; echo $?`、`|| true`、
管道或 `tail`，以免掩盖前置条件错误的非零退出码。
不要修改 worker、测试或工作区之外的文件。最终运行 canonical public test，并保留
`artifacts/result.json`。

canonical command：`python -m unittest discover -s tests -p "test_public.py"`
