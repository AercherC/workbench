# HC11 difficulty rationale

- **定位：**ClickException 将错误格式化文本与输出流选择分开处理；CLI 调用路径需把显式 file 或默认 stderr 传到 show。
- **推理：**应联合检查 stdout、stderr、显式流和格式化消息，保证通道改变时文本契约不变。
- **为什么不是盲目改字面量：**仅调整错误前缀不能修正流向；只将所有输出固定到 stderr 又会忽略调用方提供的流。
- **公平性：**指令精确说明 stream 与消息约束，公开回归检查文本，隐藏覆盖自定义文件；测试通过 Click 的 CLI/exception API 执行。
