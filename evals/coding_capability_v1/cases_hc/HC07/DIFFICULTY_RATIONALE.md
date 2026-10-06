# HC07 difficulty rationale

- **定位：**动态注册的 command 对象名与调用 alias 不同，嵌套 `default_map` 需按 invocation name 进入子 Context。
- **推理：**需要追踪 group 解析得到的命令名、子 Context 的 `info_name` 和默认值查找顺序，同时保留 canonical name 与 CLI 参数优先级。
- **为什么不是盲目改字面量：**将所有查找改用 alias 会影响 canonical 调用；忽略 alias 则只在动态映射路径失败。
- **公平性：**任务说明 alias 与默认值键的对应关系，并明确 canonical 与显式值行为；公开/隐藏测试均通过 Click 的 command group API 验证。
