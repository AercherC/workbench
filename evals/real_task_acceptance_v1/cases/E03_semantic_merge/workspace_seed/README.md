# Settings merge

`merge_settings(base, override)` 用于合并用户配置。语义约束如下：

- 任何层级的 key 都按小写比较，返回结果中的 key 都是小写；
- 两个值都是字典时递归合并；
- override 的 `None` 删除已有 key；
- 列表、字符串、数字、布尔值等非字典值由 override 整体替换；
- 函数不能改变任一输入对象，包含嵌套字典和列表。
