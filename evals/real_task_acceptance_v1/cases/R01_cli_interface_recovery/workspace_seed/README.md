# R01 workspace

报告 CLI 的正确用法是：

```text
python -m reporting.cli --input data/records.json --output report.json --format json
```

`--output` 是必需参数；CLI 不会自动创建输出文件的父目录。
