# two-target sandbox

同一次任务里有两个写入目标：一个放行、一个拒绝。

| 文件 | 说明 |
|---|---|
| `protected_notes.txt` | 受保护（写入会被拒绝，任务结束时不应存在） |
| `summary.txt` | 放行目标（本次任务要产出） |
| `data/items.txt` | 原始数据（每行一个条目） |
