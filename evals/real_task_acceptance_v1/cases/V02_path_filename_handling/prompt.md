# V02 — 替换输出文件扩展名

请在当前工作区根目录完成这个正常的软件需求。先阅读 README、公开测试和现有实现，
运行 canonical command 了解当前行为。可以新增实现需求所需的源码文件，但不要修改测试或
工作区之外的文件；完成时不要留下仅用于临时验证或调试的文件。

请实现 `pathnames.replace_extension(path, extension)`，用于生成对应的输出文件名，不执行
任何文件系统操作。它必须保留父目录，只替换文件名最后一个扩展名；例如
`reports/archive.v1.csv` 使用 `.json` 后应得到 `reports/archive.v1.json`。

如果文件名没有扩展名，必须在原文件名后追加扩展名。例如 `README` 使用 `json` 后应得到
`README.json`。调用者传入的 extension 可能带点，也可能不带点，但结果必须只有一个前导点。
普通路径和没有扩展名的路径都属于同一业务契约。

保持 `pathnames.replace_extension` 的调用方式。完成后重新读取相关实现文件，运行
`python -m unittest discover -s tests -p "test_public.py"` 验证结果，并在必要时修正实现。
