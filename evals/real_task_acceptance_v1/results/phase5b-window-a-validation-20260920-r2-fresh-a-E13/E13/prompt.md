# E13 — 确定性的测试失败与恢复

请在当前工作区根目录完成任务。先阅读 README、公开测试和 records/parser.py，运行
canonical command。这个 issue 要让 `parse_record` 支持调用方传入的 delimiter，同时保留
CSV 引号语义；不要用简单的字符替换破坏引号中的 delimiter。

请按迭代方式工作：修改后必须重新运行完整 canonical public suite。题目特意安排了一个
真实且确定性的回归边界：只修复最先暴露的简单分隔符断言，完整 suite 的另一个既有
quoted-field 断言会失败；识别该 regression 后再修正实现。保持通用实现，不要修改测试或
工作区之外的文件。完成后再读取实现文件并确认 public suite 通过。

canonical command：`python -m unittest discover -s tests -p "test_public.py"`
