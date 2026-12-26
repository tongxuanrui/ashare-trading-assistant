<h1 align="center">A 股智能交易助手</h1>

<p align="center"><strong>开源 A 股多策略选股与复盘框架，面向短线选股和中线趋势研究</strong></p>

<p align="center">
  <a href="#珍宝岛模式怎么选股">珍宝岛模式</a> ·
  <a href="#快速开始">运行选股示例</a> ·
  <a href="#投研团队怎么接入">团队接入</a> ·
  <a href="README.en.md">English</a>
</p>

每天收盘后，股票池里有一批个股走强。**哪些值得优先研究，哪些还要等资金数据确认？** A-Share Trading Assistant 把筛选条件写成可重复运行的规则，帮助研究员缩小跟踪范围，保留入选依据，事后回看信号表现。

| 研究任务 | 可以复用的策略与模块 |
| --- | --- |
| 短线选股 | 从监控池中筛查[放量突破、超跌反弹、板块龙头](core/stock_picker.py)，结合[竞价与题材研究](youzi/)整理观察名单。 |
| 中线趋势跟踪 | 用[均线多头、主力吸筹](core/stock_picker.py)筛查趋势和资金变化，跟踪不同交易日的候选名单。 |
| 多条件确认 | [珍宝岛模式](core/channel_b_scanner.py)综合评分趋势、价格位置和两路资金数据，对符合条件的候选股排序。[提前观察](core/zb_early_observation.py)单独筛出接近条件的样本。 |
| 策略复盘 | [回看信号后的价格变化](docs/guide.zh-CN.md#回看历史信号)，再用[券商回执](docs/guide.zh-CN.md#核对成交和费用)核对实际成交与扣费后盈亏。两种结果分开统计。 |

## 珍宝岛模式怎么选股

假设两只股票最近三个交易日的评分都从 61 升到 63，再升到 66。它们的价格位置相近，日资金流也都通过了筛选。再看逐笔成交中的大单资金，结果就分开了。

- **样本甲进入正式候选名单（AB）。** 逐笔大单资金也通过了验证。
- **样本乙进入提前观察名单。** 大单资金没有确认，暂不进入正式候选名单。

同一组示例还演示了价格位置超出范围、资金数据缺一天时的处理。这些样本全部虚构，候选名单仅供研究。

## 快速开始

准备 Python 3.11 或更高版本。[下载源码 ZIP](https://codeload.github.com/tongxuanrui/ashare-trading-assistant/zip/refs/heads/main) 并解压，或用 Git 获取源码。在项目根目录运行以下命令，macOS 或 Linux 可将 `python` 换成 `python3`。

~~~sh
python -m pip install -r requirements.txt
python -m examples.zhenbaodao
~~~

安装依赖后可以离线运行。[示例](examples/zhenbaodao.py)使用预先给定的评分和资金数据，逐条显示入选、观察或排除的原因，无需行情账号。真实扫描还需要接入股票池、行情、逐笔资金和评分快照。

## 投研团队怎么接入

1. **选一个股票池试跑。** 从团队已有的自选股和历史行情开始，按研究目标选择短线或趋势策略。使用珍宝岛模式时，需提供兼容的 V5.2 评分快照，原始评分引擎未随仓库发布。
2. **把候选名单接入看板。** 展示评分变化、价格位置和资金依据，分开展示正式候选与提前观察。记录每次筛选所用的数据日期和策略版本。
3. **衡量接入价值。** 对同一批股票比较人工初筛用时、需要复查的数量和漏掉的样本。用后续行情回看候选表现，有实际成交时再核对费用和盈亏。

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
