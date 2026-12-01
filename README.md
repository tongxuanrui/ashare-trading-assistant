# A 股智能交易助手 · A-Share Trading Assistant

面向 A 股投研和交易复盘的工具。导入本地行情和成交回执，即可分析盘面状态和策略权重、查看风险等级、回看历史信号，并核对成交和费用。内置示例数据，可离线体验。

## 系统架构

```mermaid
graph LR
    files["本地行情、历史信号与成交回执"] --> research["盘面分析、风险分级<br/>历史信号回看、成交对账"]
    research --> result["JSON 分析结果"]
    source["Tushare（可选）"] --> daily["日线查询"] --> quotes["JSON 日线数据"]
    report["文本报告"] --> queue["本地通知队列"]
    queue -->|配置后发送| notify["飞书或 Lark（可选）"]
```

`demo` 使用内置样例运行本地分析与复盘。接入行情服务或发送通知所需的配置见[接入数据和通知](#接入数据和通知)。

## 快速开始

在项目根目录，使用 Python 3.11 或更高版本。

~~~sh
python -m pip install -r requirements.txt
python -m ashare_assistant demo
~~~

如果系统用 `python3` 启动 Python，将命令里的 `python` 换成 `python3`。安装依赖后，演示使用虚构数据离线运行。输出包括跨数据源成交额核对、盘面状态、风险等级、历史结果及成交对账。

## 使用自己的文件

| 功能 | 命令 |
| --- | --- |
| 盘面分析和风险分级 | `python -m ashare_assistant market --input examples/market_snapshot.json` |
| 回看历史信号 | `python -m ashare_assistant outcome --date 2026-01-05 --close 10 --prices examples/historical_prices.csv` |
| 核对成交和费用 | `python -m ashare_assistant review --signals examples/signals.csv --receipts examples/receipts.csv` |
| 查看原有定时任务 | `python -m ashare_assistant tasks` |
| 将报告加入本地队列 | `python -m ashare_assistant queue --input examples/research_report.txt` |

参考 `examples/` 的字段准备自己的文件。回执按单券商、单账户导入，通过 `signal_id` 明确关联。缺少费用的记录会保持待核对状态。历史回看中的费用和滑点是模型估计，和券商回执计算的实际费用分别展示。

## 接入数据和通知

- **Tushare 日线**。在自己的进程环境设置 `TUSHARE_TOKEN`，运行 `python -m ashare_assistant daily --code 你的证券代码.交易所后缀 --start 2026-01-05 --end 2026-01-12`。代码使用六位数字及 `SH`、`SZ` 或 `BJ` 后缀。
- **飞书通知**。在进程环境设置 `OPENCLAW_FEISHU_WEBHOOK` 为自己的飞书或 Lark 机器人地址。通过 `queue` 入队，确认待发送的报告后运行 `python -m ashare_assistant dispatch`。两条命令默认使用 `var/notifications`。
- **原工作区的服务**。保留的 Level-2、PostgreSQL、ClickHouse、盘前盘后服务和定时任务需要各自的数据源与部署配置。`.env.example` 提供起点，密钥与持仓数据放在自己的运行环境。现有定时任务在启动之前需要核对交易日历、时区和接收渠道。

## 源码地图

| 原有模块 | 功能 |
| --- | --- |
| [core](core/) | 行情、盘面状态、策略权重、持仓与风控、信号账本、回放和通知队列 |
| [services](services/) | Level-2、盘前盘后简报、持仓提醒、成交回执和复盘核验 |
| [youzi](youzi/) | 情绪周期、策略微观结构、影子记录和研究回测 |
| [workflow](workflow/) · [scheduled_push](scheduled_push/) | 原有工作流与定时任务 |
| [sql](sql/) | 数据表与回执对账结构 |
| [trade_review](trade_review/) · [ashare_assistant](ashare_assistant/) | 独立复盘和统一运行入口 |

[原架构文档](docs/ARCHITECTURE.md)保留了早期架构说明。以上快速开始和本地命令对应当前精简发布版。复盘和历史研究使用已有记录，真实行情接入及飞书发送需要使用者自己的服务凭据和权限。旧环境的全套 Windows 服务迁移仍在验证范围之外。

## 本地测试

~~~sh
python -m pip install pytest
python -m pytest -q tests/test_assistant.py tests/test_review.py tests/test_signal_outcomes.py tests/test_news_shadow_research.py tests/test_market_crosscheck.py tests/test_market_hierarchy.py tests/unit/test_market_state.py
~~~

## 许可证

项目源码采用 [MIT 许可证](LICENSE)。
