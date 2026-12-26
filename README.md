<h1 align="center">A 股智能交易助手</h1>

<p align="center"><strong>面向投研团队的开源 A 股选股、资金行为分析与风险复盘框架</strong></p>

<p align="center">
  <a href="#买盘接住了多少卖压">看资金案例</a> ·
  <a href="#珍宝岛模式怎么选股">珍宝岛模式</a> ·
  <a href="#快速开始">运行示例</a> ·
  <a href="#投研团队怎么接入">团队接入</a> ·
  <a href="README.en.md">English</a>
</p>

**股价没动，有没有资金在悄悄买？盘中突然拉升，谁在卖？一波抛压过后，买盘接得住吗？**

投研团队可以从自己的股票池做短线选股和中线趋势跟踪，把成交依据和风险提示放到同一张看板上。盘后再查当时的判断有没有得到后续价格支持，哪些信号值得保留。

## 买盘接住了多少卖压

前 5 分钟主动净卖出 400 万元，后 5 分钟转为净买入 200 万元。**买盘回来了，合计仍净卖出 200 万元。** 即便主动净额转正，价格后来是否稳住，也要单独核对。

![两组独立虚构样本。后五分钟净买五百万元才在这三组中通过短时检查。另两只股票第三天都涨了百分之二，期间最低点相对次日开盘分别为负百分之零点四和负百分之六。](docs/images/flow-review.png)

[生成这份报告](#快速开始) · [查看吸筹、出货与承接的判断依据](docs/guide.zh-CN.md#资金行为与接盘风险)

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
python -m examples.flow_review --html var/flow-review.html
~~~

用浏览器打开 `var/flow-review.html`。展开「出货风险」「吸筹观察」「委托背离」「盘后雷达」，就能对照每条提示和它用到的数据。[报告示例](examples/flow_review.py)调用仓库里的规则函数，使用独立的虚构场景，不需要行情账号。

还可以分别运行[珍宝岛选股](examples/zhenbaodao.py)和[盘中拉升](examples/intraday_rise.py)两个离线示例。

~~~sh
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
