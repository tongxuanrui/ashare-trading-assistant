# 策略选股、复盘与系统接入指南

[项目首页](../README.md) · [English](guide.md)

请在同时包含 `ashare_assistant` 和 `examples` 的目录中操作。使用 Python 3.11 或更高版本，按需将命令开头的 `python` 换成 `python3`。CSV 对账和 HTML 报告只用标准库。行情分析和完整演示需要额外安装依赖。

[选股接入](#选股模块与接入条件) · [盘中拉升](#盘中突然拉升怎么判断) · [导入成交文件](#使用自己的数据) · [成交对账接口](#把对账结果接到自己的系统) · [复盘演示](#完整演示) · [系统架构](#系统架构) · [验证记录](#验证状态)

## 选股模块与接入条件

### 先看珍宝岛如何筛选

在项目根目录运行 `python -m pip install -r requirements.txt`，然后运行 `python -m examples.zhenbaodao`。四个虚构样本使用相同的三日评分和日资金流。对照样本甲，只改动一项输入，就能看到筛选结果为何变化。

| 样本 | 与甲相比 | 结果 |
| --- | --- | --- |
| 甲 | 评分走强，价格位置合适，两路资金都确认 | 进入 AB 正式候选名单 |
| 乙 | 逐笔大单资金未确认 | 只进入提前观察名单 |
| 丙 | 价格偏离 20 日均线过远 | 两份名单都不进入 |
| 丁 | 逐笔资金缺少一天记录 | 数据不足，不能当作通过或观察 |

[示例代码](../examples/zhenbaodao.py)调用现有规则函数。[回归测试](../tests/test_zhenbaodao_example.py)把同一批虚构输入交给两个扫描器，核对名单。真实扫描还会检查快照日期、数据质量、行情和入选资格。示例不计算原始 V5.2 评分，不写入候选库。

### 盘中突然拉升怎么判断

假设你看到一只股票涨了 4%。要判断有没有高位出货的风险，先分清三个问题。**刚才涨得快吗？现在的位置高吗？从开盘到现在，大单是净买还是净卖？** 三个问题用的是不同的数据。

安装依赖后，在项目根目录运行[离线示例](../examples/intraday_rise.py)。

~~~sh
python -m examples.intraday_rise
~~~

四只虚构股票的昨收都是 10 元，现价都是 10.40 元。表中净额按主动买入金额减主动卖出金额计算，从开盘累计到观察时刻，单位为万元。大单已计入整体。

| 样本 | 近一分钟涨幅 | 高于 20 日均线 | 量比 | 整体 / 大单净额 | 成交规则给出的标签 |
| --- | --- | --- | --- | --- | --- |
| 甲 | 3.2% | 1.96% | 1.8 | +1,500 / +800 | 主力共振买入 |
| 乙 | 3.2% | 9.47% | 0.4 | −1,500 / −800 | 诱多出货 |
| 丙 | 3.2% | 9.47% | 0.4 | −1,500 / +800 | 洗盘吸筹 |
| 丁 | 0.1% | 9.47% | 0.4 | −1,500 / −800 | 诱多出货 |

**先看乙和丁，区别在涨速。** 乙最近一分钟涨了 3.2%，触发异动。丁今天也涨了 4%，但刚才只涨了 0.1%，量比也低，没有触发异动。两者的累计成交标签却相同。只看「诱多出货」这几个字，连股价是不是刚刚拉升都判断不了。

**再看甲和乙，区别在价格位置和成交。** 乙的 20 日均价是 9.50 元，现价比它高 9.47%。量比只有 0.4，整体和大单又都在净卖。研究员可以把乙列为「高位缩量、价涨净卖」的复查对象。甲离均线较近，整体和大单均为净买。

**最后看乙和丙，只改大单方向。** 丙整体仍净卖 1,500 万元，大单却净买 800 万元，说明其余成交净卖了 2,300 万元。此时「洗盘吸筹」和「高位缩量拉涨」可以同时出现。看板应保留两条依据，不能用一个标签盖掉另一个。

#### 这些提示分别怎么算

| 需要核对 | 当前代码的判断（成交净额以元为单位） |
| --- | --- |
| [突然拉升或放量](../youzi/scanner/anomaly.py) | 数据源提供的涨速 ≥ 3% **或**量比 ≥ 2 就入选异动名单。示例用最近一分钟涨幅。只因量比入选时，还要另看涨速。 |
| [高位缩量](../core/five_dimension.py) | 以 20 日均线为参照，偏离率 =（现价 ÷ 均线 − 1）× 100%。偏离率 > 8% 且量比 < 0.5，技术分扣 3 分。另有一条「诱多警告」要求偏离率 > 2% 且当日资金净流出超过 1,000 万元。 |
| [价涨净卖](../core/force_analyzer.py) | 日涨幅 > 3%、整体净额 < −3,000、大单净额 < −1,000，标记「诱多出货」。股价上涨且两项均为负、未达到前述条件时，标记「疑似诱多」。这一判断不检查均线或涨速。 |
| [大单与整体的方向](../core/force_analyzer.py) | 整体净额为负、大单净额 > 1,000，标记「洗盘吸筹」。整体净额 > 5,000、大单净额 > 2,000，标记「主力共振买入」。标签描述的是成交组合，无法确定交易者身份或意图。 |

**接入时要对齐单位和时间。** 上表成交规则直接比较 `net_amt` 和 `big_net_amt` 的原始值，示例以元传入。[本地逐笔汇总](../core/l2_data_service.py)把单笔成交金额达到 30 万元的交易计入大单。五维评分另收一份以**万元**计的 `net_mf`，甲为 +1,200，其余为 −1,200。上面两条均线扣分规则都要求现价和均线为正、`net_mf` 非零。

调用成交规则前，核对交易日、截止时刻和字段完整性，明确传入 `window_scope="full_session_cumulative"`。标成 30 秒等短窗口时会返回「数据窗口不足」，漏传窗口标记却可能继续计算。返回的 `confidence` 是规则给定的分值，85 分不代表有 85% 的概率发生出货。

#### 拉升后卖压有没有加重

[持仓监控](../core/position_monitor.py)另看两个时间段。它只检查持仓，每轮结束后等待 5 分钟，可能错过两轮之间的短暂变化。

- **回看最近 30 秒。** 主动卖出金额占比至少 60%，整体净卖和大单净卖均达到 300 万元，才触发卖压规则。例如主动买入 400 万、卖出 800 万，卖出占 66.7%。若其中大单净卖 320 万，三项都满足。若大单反而净买 220 万，就不满足。
- **比较相邻两个 5 分钟。** 两段的买卖方向校验都通过，主动买入金额占比从至少 55% 降到不超过 48%，且当前净额为负，提示资金转弱。若当前成交额不足上一段的 20%，只提示缩量回落。

上述模块相互独立。[默认全市场异动接口](../youzi/data/sources.py)尚未接入实时数据，示例只替换了行情输入。珍宝岛筛选不会自动串联这些判断。接入看板时可分别记录触发时间、涨速、均线偏离、量比、累计净额和短时卖压，再按相同时间窗口[回看后续表现](#回看历史信号)。

### 团队需要准备什么

| 接入目标 | 已有代码 | 团队提供 |
| --- | --- | --- |
| 短线与中线筛选 | [监控池选股](../core/stock_picker.py)实现放量突破、均线多头、超跌反弹、板块龙头和主力吸筹。 | PostgreSQL 监控池及相应的日线、实时报价、行业和资金流接口。 |
| 盘中拉升复核 | [异动筛选、累计成交分类与高位缩量提示](#盘中突然拉升怎么判断)。持仓卖压单独监控。 | 明确周期的涨速和量比、昨收与现价、20 日均线、当日资金流、带买卖方向的逐笔成交。持仓监控还需持仓清单和 PostgreSQL 逐笔数据。 |
| 珍宝岛正式候选 | [scan](../core/channel_b_scanner.py)在股票池内筛选排序，返回评分序列、价格位置和资金数据。 | 股票池、交易日历、报价、[V5.2 快照](../services/v52_daily_snapshot.py)与评分历史、Tushare 资金流、ClickHouse 逐笔数据及 `clickhouse-driver`。快照生成脚本引用的 `tmp_screening_v5.2.py` 未随开源版发布。 |
| 提前观察 | [scan_early_observations](../core/zb_early_observation.py)独立筛选接近确认条件的样本。 | 评分和资金流数据，以及从逐笔成交汇总到 PostgreSQL 的每日特征。观察名单与正式候选分开使用。 |

**试点验收。** 固定同一批股票和数据截止时间，用人工筛选结果逐项比对，记录每只股票入选或未入选的原因。让团队复查分歧样本，统计初筛用时和复查量。再用[后续行情](#回看历史信号)独立验证，避免用未来数据决定当时的入选名单。

**能力边界。** `core/stock_picker.py` 另有五个预留策略名，当前返回空列表。`scripts/stock_picker.py` 仅输出固定提示。中线趋势规则与[个股分析](../core/stock_analyzer_pro.py)可作为扩展基础，公开版尚无独立的长线选股流程。实盘数据接入、策略收益与生产可靠性需要分别验证。

## 使用自己的数据

### 核对成交和费用

先用项目自带的信号表和成交回执跑一次对账。打开 `var/trade-review.html`，确认能看到一笔净赚 27.50 元的虚构交易，再换成自己的文件。

~~~sh
python -m ashare_assistant review --signals examples/signals.csv --receipts examples/receipts.csv --html var/trade-review.html
~~~

1. **整理表头。** 每次导入一个券商、一个账户的数据。参照[信号表](../examples/signals.csv)和[成交回执](../examples/receipts.csv)整理导出文件。`broker` 和 `account_alias` 为可选列，提供时每列的值要全表一致。
2. **对应信号。** 在回执的 `signal_id` 列填写对应的信号编号。留空的行只计入未关联回执。整笔回执缺失时，按信号编号回查券商导出记录。
3. **填写费用。** 佣金、印花税、过户费和其他费用确定为零时填 `0`，暂时未知就留空。金额可以写普通数字或 CSV 中的 `"1,030.00"`。单独的 `￥` 或 `"1,00"` 会报错并指出行号和字段。

可以把自己的文件放在本地 `var` 目录，分别命名为 `signals.csv` 和 `receipts.csv`。这个目录默认由 Git 忽略。两张表都支持 UTF-8 和 GB18030。用表格软件打开时，把证券代码和各种编号设为文本，保留开头的零。

| 要核对的内容 | 填写示例 |
| --- | --- |
| 信号在什么时候产生 | `observed_at` 填 `2026-01-06T09:30:00+08:00`，保留 `T` 和时区。每个 `signal_id` 在信号表中只能出现一次，`engine_version` 填产生信号的策略版本。 |
| 一笔委托分两次成交 | 两行回执使用相同的 `order_id` 和不同的 `trade_id`。委托 100 股，先成交 60 股再成交 40 股，两行 `filled_qty` 分别填 `60`、`40`。 |
| 委托和成交时间不同 | 成交行用 `trade_date` 和 `time` 记录成交日期和时间，例如 `2026-01-06`、`09:35:00`。若同时提供「委托时间」，它应在信号产生之后或同时，且不晚于当天成交时间。 |

~~~sh
python -m ashare_assistant review --signals var/signals.csv --receipts var/receipts.csv --html var/my-review.html
~~~

**试一次异常数据。** 复制一份示例回执，把第 3 行的 `tax` 从 `0.50` 改为空白，保留两侧逗号。把第一条命令的 `--receipts` 改成副本路径再运行。报告会提示第 3 行缺少印花税，这笔交易暂不计入已核实净盈亏。[查看对账测试](../tests/test_review_validation.py)

同一字段有两种列名时，请先确认内容一致。例如 `filled_qty` 写 100、`成交数量` 写 500 会停止导入并提示原始行号。100 与 100.0 视为同一个数量。

可以只导入成交记录。如果还有同日委托快照，填写 `order_id`、委托数量 `order_qty`、实际成交数量 `filled_qty` 和委托状态 `status`。同日同一委托只能关联一个信号。委托与成交方向、数量或状态冲突时，该信号转人工核对。部分成交后撤掉余量时，按实际成交数量核对。

打开 `var/trade-review.html`。顶部的**已核实净盈亏**只汇总成交与费用已核实的已结束交易。有关联回执时，可按报告中的行号或 JSON 的 `review_lines` 回查。底部可展开两个输入文件的 SHA-256 指纹。

**导入报错时先看源文件。** 行情 JSON 的键重复、日线 CSV 的列名重复或列数不一致，都会中止导入。成交对账遇到委托和成交的时间、状态或数量冲突时，请回查原始记录。修正后重新运行。若命令失败，已有的 HTML 文件保留上一次成功的结果。

### 把对账结果接到自己的系统

如果你已经有策略系统，可以继续用它生成信号。先选一个账户，把信号和券商导出文件整理成上面的两份 CSV，用 `signal_id` 关联。首次接入建议用脱敏样本，逐笔与原始账单核对。

- **已有看板或定时任务**可以调用上面的 `review` 命令，去掉 `--html var/trade-review.html` 即可从标准输出读取 JSON。命令报错时先处理输入问题，保留上一份核对成功的结果。
- **Python 项目**可以直接调用 [`build_report`](../trade_review/review.py)。单独对账只用 Python 标准库。在本项目根目录运行下面的示例。

~~~python
from pathlib import Path
from trade_review.review import build_report

report = build_report(Path("examples/signals.csv"), Path("examples/receipts.csv"))
for row in report["signals"]:
    print(row["signal_id"], row["sample_status"], row["realized_net_pnl"])
~~~

示例中，`demo-closed` 显示 `CLOSED_VERIFIED` 和 `27.50`，可以计入已核实净盈亏。`demo-waiting` 显示 `WAITING_FOR_RECEIPT` 和 `None`，看板应提示“缺少成交回执”，保留空值。填成零会让人误以为这笔交易刚好保本。

Python 返回的净盈亏是 `Decimal` 或 `None`，命令行 JSON 中对应金额字符串或 `null`。汇总时只计入 `CLOSED_VERIFIED` 的记录。

本地对账从文件读取数据，不会自动同步券商账户或下单。需要行情服务或消息推送时，再[单独配置](#接入行情和通知)。

### 试点验收清单

选一批运营已人工核对过的记录，保留原始账单和结论。用同一批数据跑一次 `review`，再逐条比对。跨日交易要带上对应的买入记录。

| 试点场景 | 应看到的结果 |
| --- | --- |
| 买入委托已撤，回执明确写了成交 0 股 | 显示「委托未成交」。若该信号没有任何回执，则显示「缺少成交回执」，计入待核对信号。 |
| 同一委托分两次成交 60 股和 40 股，第二条成交记录原样重复 | 统计 100 股，`duplicate_receipts` 为 1。若同日同一成交编号的数量不同，导入应报错，先核实原始记录。 |
| 买入 100 股，仅卖出 40 股，费用齐全 | 报告显示仍持有 60 股，整笔信号的净盈亏留空。 |
| 买卖已完成，卖出回执的印花税为空 | 显示「费用待核对」及原始行号。补齐账单金额重跑后，再对照净盈亏。 |
| 回执缺少信号编号 | `unlinked_receipts` 单独计数。运营补齐编号后重跑，避免从报表中漏掉这笔成交。 |

**看板验收。** 只有 `CLOSED_VERIFIED` 计入已核实净盈亏。没有符合条件的交易时显示「—」。缺回执、缺费用和记录冲突按信号去重统计。费用字段按导入值计算，费率和账单真实性仍需团队自行核实。

**评估是否值得接入。** 对比同一批数据在两种流程中的人工分钟数、漏查的异常数和误报数。把整理文件、补信号编号、查账和重跑的时间都算进去。用 `inputs` 中的文件指纹记录每次核对的数据版本。

## 完整演示

视频使用完整演示。先安装一次依赖，再用虚构数据在本地运行，无需接入券商、行情或消息服务。报告里的盘面分析、历史回看和成交对账分别使用独立样例。

~~~sh
python -m pip install -r requirements.txt
python -m ashare_assistant demo --html var/demo-review.html
~~~

用浏览器打开 `var/demo-review.html`。先看顶部的**已核实净盈亏**，再到**成交对账**查看每条信号的状态。运行 `python -m ashare_assistant demo` 可直接查看 JSON。

- **行情快照**的规则评分为 0.85。在给定成功概率 60%、失败时损失 6% 的假设下，风险等级为中等。
- **历史信号回看**从 1 月 5 日收盘价算起，后续第 1、3、5 条日线分别变化 +2%、+4%、+6%。这些价格变化不计入上面那笔交易的净盈亏。

如果系统使用 `python3`，将命令开头的 `python` 换成 `python3`。如果系统禁止全局安装，先运行 `python -m venv .venv`，再把安装和运行命令中的 `python` 换成 Windows 的 `.\.venv\Scripts\python.exe` 或 macOS、Linux 的 `.venv/bin/python`。

### 读取行情和风险快照

按[行情与风险快照](../examples/market_snapshot.json)准备 JSON 文件，替换 `--input` 后面的路径。

~~~sh
python -m ashare_assistant market --input examples/market_snapshot.json
~~~

盘面判断需要 `market.index_sh.change_pct`、非负的 `market.volatility`，以及 `market.market_breadth` 中的上涨、下跌、涨停和跌停家数。数据缺失或矛盾时，命令会报错并停止输出策略权重。`breadth_count` 为上涨和下跌家数之和。`confidence` 表示规则匹配程度（`rule_score`），不能用作预测胜率。

策略权重是单项评分系数。先将基础权重、盘面系数和策略适配系数相乘，再乘以 `0.7 + 0.3 × 规则评分`。最终结果限制在 0.1 到 1.5 之间，保留两位小数。例如在下跌趋势下，规则评分从 1 降到 0，均线多头策略的权重从 0.20 降到 0.14。各项权重无需加总为 1。

风险等级取决于你提供的两个假设。`risk.probability` 表示成功概率，`risk.severity` 表示失败时的损失比例。两者都填 0 到 1 之间的数字，含端点。JSON 结果用 `success_probability` 和 `loss_fraction_if_failed` 回显这两项。

### 回看历史信号

填写信号日期、当天收盘价和[后续日线 CSV](../examples/historical_prices.csv) 的路径。

~~~sh
python -m ashare_assistant outcome --date 2026-01-05 --close 10 --prices examples/historical_prices.csv
~~~

日线中的开盘、收盘、最高、最低和前收盘价必须为正数，开盘和收盘必须在最低价与最高价之间。成交额不能为负。无效值、重复日期会终止计算。首条后续日线成交额为零时，不输出估算净回报。滑点和费用均为估算值。

默认按日期排序，输出实际用到的 `observation_dates`。`complete` 表示有 5 条后续日线，`partial` 为 1 到 4 条，`pending` 表示还没有后续记录。默认 `calendar_verified` 为 `false`，单靠行数无法排除漏日。

若要核对交易日，另备一份独立的[交易日历 CSV](../examples/trading_dates.csv)，列名为 `trade_date`，包含信号日和之后至少 5 个交易日。加上 `--calendar` 后，程序逐日核对已提供的日线。遇到日期跳过或错位时会报告预期和实际日期，暂停计算。日历的准确性由提供方保证。

~~~sh
python -m ashare_assistant outcome --date 2026-01-05 --close 10 --prices examples/historical_prices.csv --calendar examples/trading_dates.csv
~~~

## 系统架构

**选股路径**　团队提供股票池及行情，选择[基础策略](../core/stock_picker.py)或[珍宝岛扫描器](../core/channel_b_scanner.py)，将输出接入自己的研究看板。下图展示另外可独立运行的分析与复盘命令。要追踪成交，团队需自行保留候选、信号与回执的对应关系。

### 本地分析与交易复盘

~~~mermaid
flowchart TB
    subgraph inputs["输入 · 内置样例或自有文件"]
        snapshot["行情与风险快照<br/>JSON"]
        prices["信号日期、收盘价<br/>后续日线 CSV"]
        receipts["历史信号 CSV<br/>券商成交回执 CSV"]
    end

    cli["ashare_assistant<br/>解析参数并分派命令"]
    snapshot --> cli
    prices --> cli
    receipts --> cli

    subgraph analysis["分析与复盘模块"]
        market["盘面与风控<br/>识别盘面并调整权重<br/>按成功概率与损失比例分级"]
        replay["历史信号回看<br/>校验日线并计算区间表现<br/>估算滑点与费用"]
        review["成交对账<br/>关联信号与成交回执<br/>去重、计算费用与盈亏"]
    end

    cli -->|market| market
    cli -->|outcome| replay
    cli -->|review| review
    market --> result["默认输出 JSON"]
    replay --> result
    review --> result
~~~

[命令行入口](../ashare_assistant/__main__.py)按子命令选择对应模块。`demo` 组合运行三条本地链路，并用样例演示成交额交叉核对。`demo` 和 `review` 可以额外生成[本地 HTML 报告](../ashare_assistant/report.py)。

| 模块 | 职责和实现 |
| --- | --- |
| 盘面与风控 | [盘面分类](../core/market_state.py)驱动[策略权重调整](../core/strategy_adjuster.py)。[风险分级](../core/risk_manager.py)根据输入的成功概率和失败时损失比例计算。 |
| 历史信号回看 | [历史结果计算](../core/outcome_backfill.py)读取后续行情，产出持有窗口表现以及估算的滑点和费用。 |
| 成交对账 | [复盘报告](../trade_review/review.py)用 `signal_id` 关联记录，统计重复及未关联回执，并记录两个输入文件的 SHA-256，便于核对报告对应的原始文件。 |

## 接入行情和通知

~~~mermaid
flowchart TB
    subgraph feed["可选 · Tushare 日线"]
        direction TB
        daily["daily 命令"] --> client["Tushare 客户端"]
        client <-->|查询与返回| api["Tushare 接口"]
        client --> quotes["日线 JSON"]
    end

    subgraph delivery["可选 · 报告派送"]
        direction TB
        report["本地文本报告"] --> enqueue["queue · 写入通知"]
        enqueue --> pending[("本地待发送队列")]
        pending --> dispatcher["dispatch · 过滤、去重和派送"]
        dispatcher -->|Webhook| chat["飞书或 Lark"]
        dispatcher -.->|明确失败后重试| pending
        dispatcher -->|回执不确定| held[("待人工核实")]
        held -->|确认未收到| pending
        dispatcher -->|达到重试上限| failed[("失败归档")]
    end
~~~

- **Tushare 日线**。在运行命令的终端配置 `TUSHARE_TOKEN`，然后执行 `python -m ashare_assistant daily --code 000001.SZ --start 2026-01-05 --end 2026-01-12`。命令输出日线 JSON。证券代码使用六位数字和 `SH`、`SZ` 或 `BJ` 后缀。
- **飞书或 Lark**。先运行 `python -m ashare_assistant queue --input examples/research_report.txt`，把文本报告写入本地队列 `var/notifications`。需要发送时，在同一终端配置 `OPENCLAW_FEISHU_WEBHOOK`，再运行 `python -m ashare_assistant dispatch`。
- **原有定时任务**。运行 `python -m ashare_assistant tasks` 可以查看盘前、盘中和盘后任务及时间窗口。调度运行依赖各任务使用的行情、存储和通知服务。环境变量示意见 [.env.example](../.env.example)。

查看 `dispatch` 输出时，`sent` 表示机器人接口已确认成功，`unconfirmed` 表示本轮新增的待核实条数，`awaiting_review` 表示尚未解决的总数。遇到超时或空回执时，先查看群内是否已收到，再按[通知操作指南](NOTIFICATIONS.md)用 `resolve` 归档或重新排队。审核策略也可能拦截部分行情通知。

### 扩展模块

| 原有模块 | 职责与运行依赖 |
| --- | --- |
| [Level-2 服务](../services/level2/) | 解析实时行情。存储和查询需要对应的行情数据源及配置。 |
| [数据库访问](../core/db/) · [SQL](../sql/) | 提供业务数据访问、数据库结构以及信号账本和回执对账的存储支持，接入前需配置 PostgreSQL。 |
| [youzi 研究模块](../youzi/) | 提供情绪周期、市场异动、策略研究及影子记录。部分研究依赖 Tushare 或 ClickHouse。 |
| [工作流](../workflow/) · [调度配置](../scheduled_push/config.py) | 包含盘前、盘中、盘后的任务与时间窗口，任务执行需要配置相应的数据和通知服务。 |

[历史扩展与依赖](EXTENSIONS.md)说明了四个分析模块、本地策略表及可选新闻模型的使用范围。旧多因子回测和多源新闻采集依赖未随公开版提供的适配器。其他扩展的部署情况见[验证状态](#验证状态)。

## 验证状态

**本地检查**　安装依赖前可用 `python -S -m ashare_assistant demo --review-only` 验证轻量演示。回归测试覆盖费用缺失、分批成交、时间和状态冲突、重复导入、通知重试等场景。

**跨平台验证**　[查看主分支的 GitHub Actions 记录](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml?query=branch%3Amain)。每次推送都会在 Windows、macOS 和 Ubuntu 上分别安排 Python 3.11、3.14 两组测试。

| 范围 | 当前状态 |
| --- | --- |
| 选股规则 | 使用虚构评分、资金流和行情验证候选与观察名单。未运行真实行情扫描或收益回测。 |
| 盘中拉升 | [离线测试](../tests/test_intraday_rise_example.py)核对涨速、大单方向和均线位置变化的影响，也检查短时数据被误用为开盘累计数据的情况。未验证真实盘中预警效果。 |
| 本地演示与文件导入 | 已从干净源码副本验证演示、盘面分析、历史回看、成交对账、任务查看和通知入队。 |
| 通知队列 | 已用模拟发送测试入队和派送。实际发送需要用户自己的机器人地址。 |
| 实时行情与旧部署链路 | 已保留 Level-2、PostgreSQL、ClickHouse 和定时服务源码。真实行情、飞书发送及整套部署仍待端到端联调。 |

在项目根目录按「完整演示」安装基础依赖后，执行以下命令，连同可选新闻模块一起测试。

~~~sh
python -m pip install pytest -r requirements-news.txt
python -m pytest -q tests
~~~

## 源码入口

| 模块 | 内容 |
| --- | --- |
| [ashare_assistant](../ashare_assistant/) | 本地演示、文件导入和可选服务的命令入口 |
| [core](../core/) | 行情接入、盘面分类、策略权重、风控、信号回看和通知队列 |
| [trade_review](../trade_review/) | 信号、券商回执、成交费用和盈亏核对 |
| [youzi](../youzi/) | 市场情绪周期、事件扫描、影子记录与策略研究 |
| [services](../services/) · [sql](../sql/) | 行情服务、盘前盘后简报、成交回执服务和数据库结构 |
| [workflow](../workflow/) · [scheduled_push](../scheduled_push/) | 工作流、任务时间窗口和调度入口 |

[早期架构文档](ARCHITECTURE.md)记录了原部署的设计。启动和配置以本页为准。
