<h1 align="center">A 股智能交易助手</h1>

<p align="center"><strong>面向投研团队的开源 A 股选股、资金行为分析与风险复盘框架</strong></p>

<p align="center">
  <a href="#个股研究报告">看个股报告</a> ·
  <a href="#珍宝岛模式怎么选股">珍宝岛模式</a> ·
  <a href="#快速开始">运行示例</a> ·
  <a href="#投研团队怎么接入">团队接入</a> ·
  <a href="README.en.md">English</a>
</p>

**一只股票为什么入选？拉升时大单在买还是在卖？上两次出现同样的信号，后来怎么样了？**

投研团队可以接入自己的股票池，做短线选股和中线趋势跟踪。盘后为每只候选股生成一份报告，把入选理由、资金分歧、历史表现和当前策略权重放在一起，方便研究员决定先复核哪一只。

## 个股研究报告

**示例科技通过了四项选股检查，为什么还标着「优先复核」？**

这只虚构股票的评分从 61 升到 66，价格靠近 20 日均线，日资金流和逐笔大单都通过了筛选。全天主动净买入 600 万元，**收盘前 10 分钟却净卖出 200 万元**。再查同一只股票、同一版本策略的最近两次已到期信号，从次日开盘到第 3 个交易日收盘分别为 **−1% 和 −3%**。

![示例科技的个股研究报告。左栏列出评分、价格和两路资金，右栏核对全天买盘和尾盘卖压。](docs/images/stock-report.png)

报告也会解释**策略权重为什么变了**。示例盘面被识别为上涨趋势，放量突破权重从 1.00 调到 1.38，超跌反弹从 0.80 调到 0.23。权重跟随市场状态变化。历史信号连续两次未涨会提高复核优先级，保留当时的选股判断，方便事后查证。

[生成完整报告](#快速开始) · [换成自己的股票数据](docs/guide.zh-CN.md#个股研究报告) · [查看吸筹、出货与承接的判断依据](docs/guide.zh-CN.md#资金行为与接盘风险)

## 投研团队可以用它查什么

| 研究问题 | 可以复用的策略与模块 |
| --- | --- |
| 哪些股票值得跟踪？ | [放量突破、超跌反弹、板块龙头、均线多头](core/stock_picker.py)与[珍宝岛模式](#珍宝岛模式怎么选股)帮助缩小候选范围。 |
| 股价横盘，也有吸筹迹象吗？ | [隐形吸筹观察](services/hidden_accum_shadow.py)对照换手、价格变化、主动净买和中小单方向，分档记录，后续再验证。 |
| 高开有人接，还是追高风险？ | [弱转强](youzi/tactics/engine.py)与[竞价风险](youzi/risk_scan.py)分别检查。成交活跃的股票可以同时入选和触发风险提醒。 |
| 拉升时有没有出货迹象？ | [复核高位缩量、价涨净卖](#盘中拉升与高位出货风险)，再查委托与实际成交是否背离、短时卖压是否加重。 |
| 哪些判断经得起复盘？ | [对比后续最低价与基准表现](core/ab_outcome_store.py)，再用[券商回执](docs/guide.zh-CN.md#核对成交和费用)核对真实成交和费用，分开统计。 |

这些模块可按需接入。全市场实时异动需要自备行情源。成交数据能显示哪些规模的交易偏买或偏卖，无法认定交易者身份，也不能保证买入后价格企稳。

## 珍宝岛模式怎么选股

假设两只股票最近三个交易日的评分都从 61 升到 63，再升到 66。它们的价格位置相近，日资金流也都通过了筛选。再看逐笔成交中的大单资金，结果就分开了。

- **样本甲进入正式候选名单（AB）。** 逐笔大单资金也通过了验证。
- **样本乙进入提前观察名单。** 大单资金没有确认，暂不进入正式候选名单。

同一组示例还演示了价格位置超出范围、资金数据缺一天时的处理。这些样本全部虚构，候选名单仅供研究。

## 盘中拉升与高位出货风险

两只虚构股票昨收都是 10 元，现在都涨到 10.40 元，最近一分钟的涨幅也都是 3.2%。只看涨幅榜，很难看出它们的差别。

- **甲的买盘跟上了。** 现价高于 20 日均线 1.96%。从开盘算起，主动买入比主动卖出多 1,500 万元，其中大单净买入 800 万元。
- **乙的股价在涨，大单却在卖。** 现价高于 20 日均线 9.47%，量比只有 0.4，成交偏淡。开盘以来整体净卖出 1,500 万元，其中大单净卖出 800 万元。

乙同时出现了「高位缩量」和「诱多出货」两条提示。**只把大单改成净买入 800 万元，成交标签就会变成「洗盘吸筹」，高位缩量的提示仍然保留。** 研究员可以据此复查大单与其他成交为什么方向相反。单凭这些数据无法认定谁在出货。

[对照四组样本，了解触发条件和数据要求](docs/guide.zh-CN.md#盘中突然拉升怎么判断)

## 快速开始

准备 Python 3.11 或更高版本。[下载源码 ZIP](https://codeload.github.com/tongxuanrui/ashare-trading-assistant/zip/refs/heads/main) 并解压，或用 Git 获取源码。在项目根目录运行以下命令，macOS 或 Linux 可将 `python` 换成 `python3`。

~~~sh
python -m pip install -r requirements.txt
python -m ashare_assistant stock --input examples/stock.json --html var/stock-report.html
~~~

用浏览器打开 `var/stock-report.html`，往下看每次信号的表现，展开最后一节查看 10 项策略的调整依据。[示例数据](examples/stock.json)全部虚构，可离线运行。去掉 `--html var/stock-report.html` 即可输出 JSON，供团队看板读取。

还可以单独对照[买盘承接与卖压](docs/images/flow-review.png)、[珍宝岛选股](examples/zhenbaodao.py)和[盘中拉升](examples/intraday_rise.py)的不同情形。

~~~sh
python -m examples.flow_review --html var/flow-review.html
python -m examples.zhenbaodao
python -m examples.intraday_rise
~~~

## 投研团队怎么接入

1. **选一个股票池试跑。** 从团队已有的自选股和历史行情开始，按研究目标选择短线或趋势策略。使用珍宝岛模式时，需提供兼容的 V5.2 评分快照，原始评分引擎未随仓库发布。
2. **把风险提示放在候选旁边。** 例如一只股票同时命中「弱转强」和「爆量高开」，看板保留两个原因和数据时间，让研究员优先复核分歧样本。
3. **用自己的数据验收。** 比较接入前后的人工初筛用时。固定候选名单，分组对比有无风险提示的样本，观察后续最低价和相对基准表现，另行核对实际成交。

[选股模块与接入条件](docs/guide.zh-CN.md#选股模块与接入条件) · [系统架构](docs/guide.zh-CN.md#系统架构) · [验证范围](docs/guide.zh-CN.md#验证状态)

## 成交复盘与视频

下面的 **1 分 26 秒视频**演示如何读懂成交报告、核对费用和导入自己的 CSV。选股规则请看上方的[珍宝岛示例](#快速开始)。

https://github.com/user-attachments/assets/c40d8de7-c32f-4c10-bc02-45c19273dd41

<details>
<summary>查看成交对账报告和运行方法</summary>

Windows 解压后双击 `start-demo.cmd`，或在项目根目录执行下面的命令。这个对账示例只用 Python 标准库。

~~~sh
python -m ashare_assistant demo --review-only --html var/sample-review.html
~~~

打开 `var/sample-review.html` 查看[虚构信号](examples/signals.csv)与[成交回执](examples/receipts.csv)的核对结果。

![一笔交易的净盈亏已核实，另一条信号缺少成交回执](docs/images/review-demo.png)

[导入自己的数据](docs/guide.zh-CN.md#使用自己的数据) · [视频中的完整复盘演示](docs/guide.zh-CN.md#完整演示) · [接入行情和通知](docs/guide.zh-CN.md#接入行情和通知)

</details>

本项目用于量化研究，不提供投资建议或收益承诺。示例不会自动下单。

[自动化测试](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml) · [MIT 许可证](LICENSE) · [反馈问题](https://github.com/tongxuanrui/ashare-trading-assistant/issues)时请使用虚构数据，移除账号、密钥和交易明细。
