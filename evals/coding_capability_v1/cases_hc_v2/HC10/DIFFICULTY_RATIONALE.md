# HC10 difficulty rationale

- **定位：**recorder 暴露的列表与 `warnings.catch_warnings(record=True)` 活跃写入目标共享对象身份；清理操作需保留这条引用关系。
- **推理：**需要观察 clear 前后的列表内容、对象身份和后续 warning 采集，并确认既有 pop 语义不变。
- **为什么不是盲目改字面量：**重新绑定空列表会让 recorder 与标准库仍持有的旧列表分叉；应在原对象上清空。
- **公平性：**指令限定在公开 recorder 行为，回归覆盖 pop，隐藏重复 clear 后再采集；用例不需要外部进程或平台能力。
