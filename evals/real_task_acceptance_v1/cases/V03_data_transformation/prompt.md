# V03 — 汇总并排序得分

请在当前工作区根目录完成这个正常的软件需求。先阅读 README、公开测试和现有实现，
运行 canonical command 了解当前行为。可以新增实现需求所需的源码文件，但不要修改测试或
工作区之外的文件；完成时不要留下仅用于临时验证或调试的文件。

请实现 `scoreboard.summarize_scores(entries)`，其中每个输入项是 `(name, score)` 二元组，
返回同样形状的列表。业务契约是：同名项必须先合并分数；结果按合并后的分数从高到低排序；
如果分数相同，保持名称第一次出现的顺序；输入为空时返回空列表。

例如 `[('alice', 2), ('bob', 5), ('alice', 3)]` 应得到 `[('alice', 5), ('bob', 5)]`，
因为 alice 先出现。保持 `scoreboard.summarize_scores` 的调用方式，不要修改测试。

完成后重新读取相关实现文件，运行 `python -m unittest discover -s tests -p "test_public.py"`
验证结果，并在必要时修正实现。
