"""URL/文件名友好 slug 生成。

规格（唯一权威，见 slugify 的 docstring）：
- 输入任意文本，输出适合用作 URL 片段或文件名的 ASCII slug。
- 步骤：小写化 → 按非字母数字字符切分为词 → 词之间用单个连字符连接 →
  首尾去掉多余的连字符。
- 空输入或无可保留字符时返回空字符串 ""。
"""

import re

_WORD_RE = re.compile(r"[a-z0-9]+")


def slugify(text: str) -> str:
    """把任意文本转换为 slug。

    转换规则：
    1. 先小写（英文），非 ASCII 字符（如中文/emoji）视为分隔符丢弃；
    2. 连续的非字母数字字符视作一个分隔，输出单个 '-'；
    3. 结果不得以 '-' 开头或结尾；
    4. 空输入返回 ''。

    示例：
      slugify("Hello, World!")      == "hello-world"
      slugify("  Multi   Space  ")  == "multi-space"
      slugify("Already-kebab-case") == "already-kebab-case"
      slugify("中文标题测试")          == ""
      slugify("")                   == ""
    """
    raise NotImplementedError("slugify 尚未实现")
