<h1 align="center">A 股智能交易助手</h1>

<p align="center"><strong>面向量化投研和交易运营团队的开源盘后对账组件</strong></p>

<p align="center">
  <a href="#团队怎么接入">团队接入</a> ·
  <a href="#快速开始">离线体验</a> ·
  <a href="docs/guide.zh-CN.md#使用自己的数据">导入 CSV</a> ·
  <a href="README.en.md">English</a>
</p>

把 A-Share Trading Assistant 接入现有投研系统，程序会按信号编号核对券商的委托、成交和费用。**运营可以从逐行对表改为集中核查异常，投研可以用实际成交后的净盈亏复盘策略。**

举个例子，策略发出了买入信号，成交表里却找不到记录。如果券商回执确认买单已撤、成交为零，报告会标记「委托未成交」。如果连回执都没有，报告会标记「缺少成交回执」，提醒运营继续查。

| 团队 | 接入后能做什么 |
| --- | --- |
| 交易运营 | 按信号编号追查缺失的回执。费用缺失或委托与成交数量不符时，按报告里的行号回查原表。 |
| 量化投研 | 区分已平仓和仍有持仓的交易，用输出中的策略版本在自己的看板里分组复盘。 |
| 平台研发 | 在已有的盘后任务中复用对账逻辑，随报表保存输入文件指纹，方便追溯数据来源。 |

## 团队怎么接入

1. **选一个账户试跑。** 用同一券商、同一账户的脱敏历史数据，参照[信号表](examples/signals.csv)和[成交回执](examples/receipts.csv)整理两份 CSV。团队负责用 `signal_id` 标明成交对应的信号。
2. **与现有报表核对。** 运营打开本地 HTML 报告，逐笔对照原始账单。重点检查分批成交、重复回执和缺失费用。对比两种流程的人工核对用时、漏查和误报情况。
3. **接入日常流程。** 结果核对一致后，由现有系统[调用 Python 函数或读取 JSON](docs/guide.zh-CN.md#把对账结果接到自己的系统)，将已核实的交易和待查记录分开展示。

本地对账读取导出文件，无需登录券商，不会下单。汇总只覆盖导入信号中已核实的平仓交易。账户总资产和持仓浮盈亏需另行核算。

[查看试点验收清单](docs/guide.zh-CN.md#试点验收清单) · [系统架构](docs/guide.zh-CN.md#系统架构) · [已验证的能力与限制](docs/guide.zh-CN.md#验证状态)

## 一份盘后报告

下面是虚构样例。两条信号中，一笔扣费后净赚 **27.50 元**，另一笔缺回执，报告将净盈亏留空，交给运营核对。

![盘后对账报告，一笔交易已核实，一条信号缺少成交回执](docs/images/review-demo.png)

## 快速开始

准备 **Python 3.11 或更高版本**。离线对账示例只用 Python 标准库。

**Windows** 可以[下载源码 ZIP](https://codeload.github.com/tongxuanrui/ashare-trading-assistant/zip/refs/heads/main)，完整解压后双击 `start-demo.cmd`，浏览器会打开报告。

**使用终端**时，已有源码可在项目根目录只运行最后一行。macOS 或 Linux 上可将 `python` 换成 `python3`。

~~~sh
git clone https://github.com/tongxuanrui/ashare-trading-assistant.git
cd ashare-trading-assistant
python -m ashare_assistant demo --review-only --html var/sample-review.html
~~~

打开 `var/sample-review.html`，点击「查看首条待核对信号」。展开「换成自己的 CSV 文件」可查看导入命令。

[导入自己的数据](docs/guide.zh-CN.md#核对成交和费用) · [回看历史信号](docs/guide.zh-CN.md#回看历史信号) · [接入 Tushare 和飞书](docs/guide.zh-CN.md#接入行情和通知)

**视频教程 · 1 分 26 秒**　从样例报告核对费用，再换成自己的 CSV。视频使用[完整演示](docs/guide.zh-CN.md#完整演示)，需要先安装依赖。

https://github.com/user-attachments/assets/c40d8de7-c32f-4c10-bc02-45c19273dd41

[自动化测试](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml) · [MIT 许可证](LICENSE) · [反馈问题](https://github.com/tongxuanrui/ashare-trading-assistant/issues)时请使用虚构数据，移除账号、密钥和交易明细。
