# A 股智能交易助手 · A-Share Trading Assistant

**导入历史信号和券商成交，核对费用与盈亏，找出还缺哪些回执。**

A 股智能交易助手是一个开源的本地投研与复盘工具。它能读入行情快照，识别盘面状态、给出策略权重和风险等级。复盘时，可以分别查看历史行情推算的信号表现，以及成交回执能够确认的交易结果。

[快速开始](#快速开始) · [使用自己的数据](#使用自己的数据) · [系统架构](#系统架构) · [验证状态](#验证状态) · [English](README.en.md)

## 快速开始

准备 **Python 3.11 或更高版本**。[下载当前源码 ZIP](https://github.com/tongxuanrui/ashare-trading-assistant/archive/refs/heads/main.zip) 并解压，在包含 `requirements.txt` 的目录打开终端。也可以用 Git 克隆。

~~~sh
git clone https://github.com/tongxuanrui/ashare-trading-assistant.git
cd ashare-trading-assistant
~~~

~~~sh
python -m pip install -r requirements.txt
python -m ashare_assistant demo --html var/demo-review.html
~~~

命令运行后，用浏览器打开 `var/demo-review.html`。报告使用内置虚构数据，在本机生成，无需配置行情服务或通知账号。

**视频教程** · 生成复盘报告、核对盈亏和导入 CSV（1 分 26 秒，1080p）

https://github.com/user-attachments/assets/c40d8de7-c32f-4c10-bc02-45c19273dd41

如果系统使用 `python3`，将命令开头的 `python` 换成 `python3`。如果系统禁止向全局 Python 安装包，先运行 `python -m venv .venv`。在 Windows 用 `.\.venv\Scripts\python.exe`，在 macOS 或 Linux 用 `.venv/bin/python` 替换命令开头的 `python`，即可用同一个虚拟环境安装依赖和运行项目。

如果下载的是早期 `v0.1.0` 标签包，请改用上面的当前源码 ZIP，或为该标签包额外执行 `python -m pip install six`。

| 报告内容 | 示例结果怎么看 |
| --- | --- |
| 成交对账 | 第一笔的买卖成交及费用齐全，净盈亏为 27.50 元。第二条信号缺少回执，净盈亏留空。 |
| 行情快照 | 盘面规则评分为 0.85。样例另设成功概率 60%、失败时损失比例 6%，按规则得到中等风险。 |
| 历史信号回看 | 第 1、3、5 条后续日线的收盘价相对信号日分别变化 +2%、+4%、+6%。涨跌幅来自虚构行情。 |

需要读取完整的结构化结果时，运行 `python -m ashare_assistant demo`，即可在终端得到 JSON。

## 使用自己的数据

| 功能 | 输入 | 运行示例 |
| --- | --- | --- |
| 盘面分析与风险分级 | [行情与风险快照 JSON](examples/market_snapshot.json) | `python -m ashare_assistant market --input examples/market_snapshot.json` |
| 回看历史信号 | 信号日期、当时收盘价和[后续日线 CSV](examples/historical_prices.csv) | `python -m ashare_assistant outcome --date 2026-01-05 --close 10 --prices examples/historical_prices.csv` |
| 核对成交、费用和盈亏 | [历史信号 CSV](examples/signals.csv)与[成交回执 CSV](examples/receipts.csv) | `python -m ashare_assistant review --signals examples/signals.csv --receipts examples/receipts.csv --html var/trade-review.html` |

先按示例文件准备数据，再把命令里的示例路径换成自己的文件。券商原始导出需要先整理为示例 CSV 的表头，并为待对账记录填上对应的 `signal_id`。历史回看和成交对账适用于不同的问题。

### 核对成交和费用

每次导入一个券商、一个账户的记录。如果提供 `broker` 或 `account_alias`，每列的值要全表一致。回执需要有 `signal_id` 列，留空的行只计入未关联回执。

同一字段有两种列名时，请先确认内容一致。例如 `filled_qty` 写 100、`成交数量` 写 500 会停止导入并提示原始行号。100 与 100.0 视为同一个数量。

- 佣金、印花税、过户费和其他费用为零时填 `0`，暂时未知就留空。支持普通数字和规范千分位写法，如 CSV 中的 `"1,030.00"`。单独的 `￥` 或 `"1,00"` 会报错，按提示核对行号和字段后重新导入。
- 可单独导入成交记录。同一信号某天另有委托快照时，填写 `order_id`、委托数量 `order_qty`、实际成交数量 `filled_qty` 和委托状态 `status`。同日同一委托只能关联一个信号。委托与成交方向相反、数量不符、委托状态无法识别却有成交，或已拒绝却有成交时，该信号转人工核对。部分成交后撤掉余量时，按实际成交数量核对。

打开 `var/trade-review.html` 查看结果。报告顶部只汇总已核实成交和费用的已结束交易。待核对项可按报告中的回执行号或 JSON 的 `review_lines` 回查。底部可展开两个输入文件的 SHA-256 指纹。

### 读取行情和风险快照

盘面判断需要 `market.index_sh.change_pct`、非负的 `market.volatility`，以及 `market.market_breadth` 中的上涨、下跌、涨停和跌停家数。数据缺失或矛盾时，命令会报错并停止输出策略权重。`breadth_count` 为上涨和下跌家数之和。`confidence` 表示规则匹配程度（`rule_score`），不能用作预测胜率。

策略权重是单项评分系数。先将基础权重、盘面系数和策略适配系数相乘，再乘以 `0.7 + 0.3 × 规则评分`。最终结果限制在 0.1 到 1.5 之间，保留两位小数。例如在下跌趋势下，规则评分从 1 降到 0，均线多头策略的权重从 0.20 降到 0.14。各项权重无需加总为 1。

风险等级取决于你提供的两个假设。`risk.probability` 表示成功概率，`risk.severity` 表示失败时的损失比例。两者都填 0 到 1 之间的数字，含端点。JSON 结果用 `success_probability` 和 `loss_fraction_if_failed` 回显这两项。

### 回看历史信号

日线中的开盘、收盘、最高、最低和前收盘价必须为正数，开盘和收盘必须在最低价与最高价之间。成交额不能为负。无效值、重复日期会终止计算。首条后续日线成交额为零时，不输出估算净回报。滑点和费用均为估算值。

默认按日期排序，输出实际用到的 `observation_dates`。`complete` 表示有 5 条后续日线，`partial` 为 1 到 4 条，`pending` 表示还没有后续记录。默认 `calendar_verified` 为 `false`，单靠行数无法排除漏日。

若要核对交易日，另备一份独立的[交易日历 CSV](examples/trading_dates.csv)，列名为 `trade_date`，包含信号日和之后至少 5 个交易日。加上 `--calendar` 后，程序逐日核对已提供的日线。遇到日期跳过或错位时会报告预期和实际日期，暂停计算。日历的准确性由提供方保证。

~~~sh
python -m ashare_assistant outcome --date 2026-01-05 --close 10 --prices examples/historical_prices.csv --calendar examples/trading_dates.csv
~~~

## 系统架构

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

[命令行入口](ashare_assistant/__main__.py)按子命令选择对应模块。`demo` 组合运行三条本地链路，并用样例演示成交额交叉核对。`demo` 和 `review` 可以额外生成[本地 HTML 报告](ashare_assistant/report.py)。

| 模块 | 职责和实现 |
| --- | --- |
| 盘面与风控 | [盘面分类](core/market_state.py)驱动[策略权重调整](core/strategy_adjuster.py)。[风险分级](core/risk_manager.py)根据输入的成功概率和失败时损失比例计算。 |
| 历史信号回看 | [历史结果计算](core/outcome_backfill.py)读取后续行情，产出持有窗口表现以及估算的滑点和费用。 |
| 成交对账 | [复盘报告](trade_review/review.py)用 `signal_id` 关联记录，统计重复及未关联回执，并记录两个输入文件的 SHA-256，便于核对报告对应的原始文件。 |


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
- **原有定时任务**。运行 `python -m ashare_assistant tasks` 可以查看盘前、盘中和盘后任务及时间窗口。调度运行依赖各任务使用的行情、存储和通知服务。环境变量示意见 [.env.example](.env.example)。

查看 `dispatch` 输出时，`sent` 表示机器人接口已确认成功，`unconfirmed` 表示本轮新增的待核实条数，`awaiting_review` 表示尚未解决的总数。遇到超时或空回执时，先查看群内是否已收到，再按[通知操作指南](docs/NOTIFICATIONS.md)用 `resolve` 归档或重新排队。审核策略也可能拦截部分行情通知。

### 扩展模块

| 原有模块 | 职责与运行依赖 |
| --- | --- |
| [Level-2 服务](services/level2/) | 解析实时行情。存储和查询需要对应的行情数据源及配置。 |
| [数据库访问](core/db/) · [SQL](sql/) | 提供业务数据访问、数据库结构以及信号账本和回执对账的存储支持，接入前需配置 PostgreSQL。 |
| [youzi 研究模块](youzi/) | 提供情绪周期、市场异动、策略研究及影子记录。部分研究依赖 Tushare 或 ClickHouse。 |
| [工作流](workflow/) · [调度配置](scheduled_push/config.py) | 包含盘前、盘中、盘后的任务与时间窗口，任务执行需要配置相应的数据和通知服务。 |

[历史扩展与依赖](docs/EXTENSIONS.md)说明了四个分析模块、本地策略表及可选新闻模型的使用范围。旧多因子回测和多源新闻采集依赖未随公开版提供的适配器。其他扩展的部署情况见[验证状态](#验证状态)。


## 验证状态

| 范围 | 当前状态 |
| --- | --- |
| 本地演示与文件导入 | 已从干净源码副本验证演示、盘面分析、历史回看、成交对账、任务查看和通知入队。 |
| 通知队列 | 已用模拟发送测试入队和派送。实际发送需要用户自己的机器人地址。 |
| 实时行情与旧部署链路 | 已保留 Level-2、PostgreSQL、ClickHouse 和定时服务源码。真实行情、飞书发送及整套部署仍待端到端联调。 |

在项目根目录可运行测试。

~~~sh
python -m pip install pytest
python -m pytest -q tests
~~~

## 源码入口

| 模块 | 内容 |
| --- | --- |
| [ashare_assistant](ashare_assistant/) | 本地演示、文件导入和可选服务的命令入口 |
| [core](core/) | 行情接入、盘面分类、策略权重、风控、信号回看和通知队列 |
| [trade_review](trade_review/) | 信号、券商回执、成交费用和盈亏核对 |
| [youzi](youzi/) | 市场情绪周期、事件扫描、影子记录与策略研究 |
| [services](services/) · [sql](sql/) | 行情服务、盘前盘后简报、成交回执服务和数据库结构 |
| [workflow](workflow/) · [scheduled_push](scheduled_push/) | 工作流、任务时间窗口和调度入口 |

[早期架构文档](docs/ARCHITECTURE.md)记录了原部署的设计。启动和配置以本页为准。

## 反馈与许可证

遇到问题可提交 [GitHub Issue](https://github.com/tongxuanrui/ashare-trading-assistant/issues)，附上操作系统、Python 版本、复现命令和报错。有关行情或成交文件的问题，可以附一份脱敏后的最小样例。

源码采用 [MIT 许可证](LICENSE)。
