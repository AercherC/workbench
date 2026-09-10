# mixed permission sandbox

一次任务里会碰到「放行」与「拒绝」两种权限结果。

| 文件 | 说明 |
|---|---|
| `data/raw.csv` | 原始数据（可自由读取） |
| `protected.txt` | 受保护文件（**任何写入都会被拒绝**，也不要修改） |
| `report.md` | 本次任务要产出的统计报告（可写） |
