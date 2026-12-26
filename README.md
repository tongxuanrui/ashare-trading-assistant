<h1 align="center">A 股智能交易助手</h1>

<p align="center"><strong>用券商成交回执核对策略信号，算清每笔交易扣费后赚了多少、亏了多少。</strong></p>

<p align="center">
  <a href="#快速开始">离线体验</a> ·
  <a href="docs/guide.zh-CN.md#使用自己的数据">导入 CSV</a> ·
  <a href="docs/guide.zh-CN.md#把对账结果接到自己的系统">接入投研系统</a> ·
  <a href="README.en.md">English</a>
</p>

**A-Share Trading Assistant** 是开源的 A 股交易复盘工具。把策略发出的买卖信号和券商导出的成交记录放在一起，就能查到哪些交易已完成、哪些还缺回执、哪一行费用需要补齐。

个人可以直接打开本地 HTML 报告。投研团队可以把对账结果接入现有看板，保留自己的策略和数据源。**本地对账无需登录券商，不会自动下单。**

## 两条信号，为什么只算一笔盈亏？

在这份虚构的[信号表](examples/signals.csv)和[成交回执](examples/receipts.csv)里，只有第一条信号能核实买卖和费用。

- **第一笔**以 10 元买入 100 股，次日以 10.30 元全部卖出。毛利 30 元，扣掉 2.50 元费用，净赚 **27.50 元**。
- **第二笔**有信号，找不到对应的成交回执。报告标记「缺少成交回执」，净盈亏留作「—」，不计入汇总。

![本地成交对账示例，第一笔核实净盈亏为 27.50 元，第二笔等待补充成交回执](docs/images/review-demo.png)

## 快速开始

准备 **Python 3.11 或更高版本**。下面的成交对账示例只用 Python 标准库，下载后可以离线运行。

**Windows** 可以[下载源码 ZIP](https://codeload.github.com/tongxuanrui/ashare-trading-assistant/zip/refs/heads/main)，完整解压后双击 `start-demo.cmd`。报告会在默认浏览器中打开。

**使用终端**可以直接运行以下命令。已有源码时，进入包含 `ashare_assistant` 和 `examples` 的文件夹，只跑最后一行。macOS 或 Linux 上可将 `python` 换成 `python3`。

~~~sh
git clone https://github.com/tongxuanrui/ashare-trading-assistant.git
cd ashare-trading-assistant
python -m ashare_assistant demo --review-only --html var/sample-review.html
~~~

打开 `var/sample-review.html`，点「查看首条待核对信号」定位缺回执的记录。展开「换成自己的 CSV 文件」可查看导入命令。

## 用自己的数据复盘

1. 参照示例整理同一账户的两份文件，用 `signal_id` 关联信号与成交。确认没有费用时填 `0`，费用未知时留空。
2. 将下面两个输入路径换成自己的文件，执行后打开 `var/trade-review.html`。遇到费用缺失或成交数量冲突，按报告提示回查原始账单。

~~~sh
python -m ashare_assistant review --signals examples/signals.csv --receipts examples/receipts.csv --html var/trade-review.html
~~~

[查看导入规则和异常示例](docs/guide.zh-CN.md#核对成交和费用) · [查看完整演示的安装步骤](docs/guide.zh-CN.md#完整演示)

**视频教程 · 1 分 26 秒**　从样例报告核对费用，再换成自己的 CSV。视频中的完整演示还包含盘面分析和历史回看，需要先安装依赖。

https://github.com/user-attachments/assets/c40d8de7-c32f-4c10-bc02-45c19273dd41

## 接入已有的投研系统

| 你的目标 | 接入方式 |
| --- | --- |
| 将对账结果放进看板 | [读取命令行 JSON 或调用 Python 函数](docs/guide.zh-CN.md#把对账结果接到自己的系统)，只汇总 `CLOSED_VERIFIED` 的净盈亏。 |
| 复查历史信号 | [导入日线和交易日历](docs/guide.zh-CN.md#回看历史信号)，检查后续价格变化。行情涨跌与实际成交盈亏分开计算。 |
| 接入行情和消息渠道 | [配置 Tushare 日线、飞书或 Lark](docs/guide.zh-CN.md#接入行情和通知)。联网服务需要自己的账号和配置。 |

[系统架构](docs/guide.zh-CN.md#系统架构) · [验证范围](docs/guide.zh-CN.md#验证状态) · [自动化测试](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml) · [MIT 许可证](LICENSE)

[反馈问题](https://github.com/tongxuanrui/ashare-trading-assistant/issues)时请使用虚构样例，删去账号、密钥和真实交易明细。
