# A-Share Trading Assistant

**Replay trading signals against local market data and reconcile actual fills, fees, and P&L against broker records.**

A local tool for research and trade review in China's A-share market. Analyze a market snapshot, inspect strategy weights and risk levels, and review price-based signal outcomes alongside results confirmed by execution records.

[Quick start](#quick-start) · [Use your own data](#use-your-own-data) · [Architecture](#architecture) · [Verification](#verification) · [简体中文](README.md)

## Quick start

Use **Python 3.11 or later**. [Download the source ZIP](https://github.com/tongxuanrui/ashare-trading-assistant/archive/refs/heads/main.zip), extract it, and open a terminal in the directory containing `requirements.txt`. You can also clone the repository.

~~~sh
git clone https://github.com/tongxuanrui/ashare-trading-assistant.git
cd ashare-trading-assistant
~~~

~~~sh
python -m pip install -r requirements.txt
python -m ashare_assistant demo
~~~

Use `python3` in place of `python` where required. After dependencies are installed, the demo runs offline with synthetic data and prints JSON.

| Output | What the sample shows |
| --- | --- |
| Market snapshot | `trend_up` is the detected regime. `strategy_weights` gives the corresponding weights. |
| Risk assessment | `Medium` is the risk level calculated from the supplied probability and severity. |
| Signal replay | `complete` indicates that the price data covers the sample replay window. |
| Execution review | `CLOSED_VERIFIED` identifies a reconciled trade with fills and fees, producing CNY 27.50 in net P&L. `WAITING_FOR_RECEIPT` identifies a signal awaiting its execution records. |

## Use your own data

| Task | Input | Example |
| --- | --- | --- |
| Analyze the market and assess risk | [Market and risk snapshot JSON](examples/market_snapshot.json) | `python -m ashare_assistant market --input examples/market_snapshot.json` |
| Replay a historical signal | Signal date, its closing price, and [subsequent daily prices CSV](examples/historical_prices.csv) | `python -m ashare_assistant outcome --date 2026-01-05 --close 10 --prices examples/historical_prices.csv` |
| Reconcile executions and fees | [Signals CSV](examples/signals.csv) and [broker receipts CSV](examples/receipts.csv) | `python -m ashare_assistant review --signals examples/signals.csv --receipts examples/receipts.csv` |

Follow the sample columns and replace the example paths with your files. Signal replay estimates market outcomes and trading costs from daily prices. Reconciliation checks actual fills and fees for one broker and one account per import. It uses `signal_id` to link records and reports when evidence is incomplete.

## Architecture

~~~mermaid
graph LR
    market["Market and risk snapshot"] --> analyze["Regime, strategy weights, and risk level"]
    history["Signal date and daily prices"] --> replay["Historical signal replay"]
    receipts["Signals and broker execution records"] --> reconcile["Fill, fee, and P&L reconciliation"]
    analyze --> result["Local JSON results"]
    replay --> result
    reconcile --> result
~~~

The [CLI](ashare_assistant/__main__.py) connects local files to the analysis and review modules. Market data queries and chat notifications can be configured separately.

## Market data and notifications

~~~mermaid
graph LR
    source["Tushare daily prices"] --> daily["Query daily prices"] --> quotes["Daily price JSON"]
    report["Local text report"] --> queue["Notification queue"] --> notify["Feishu or Lark"]
~~~

- **Tushare daily prices.** Set `TUSHARE_TOKEN` in your terminal. Run `python -m ashare_assistant daily --code 000001.SZ --start 2026-01-05 --end 2026-01-12` to print daily prices as JSON.
- **Feishu or Lark.** Run `python -m ashare_assistant queue --input examples/research_report.txt` to queue a report in `var/notifications`. Set `OPENCLAW_FEISHU_WEBHOOK` and run `python -m ashare_assistant dispatch` when ready to send it.
- **Schedules.** Run `python -m ashare_assistant tasks` to list the original task schedule. Executing the scheduled services requires their corresponding data, storage, and notification settings. See the [environment variable examples](.env.example).

## Verification

| Area | Status |
| --- | --- |
| Offline demo and local commands | Verified from a clean source copy, including market analysis, replay, reconciliation, schedule listing, and queuing. |
| Notification dispatch | Queue and dispatch behavior tested with a simulated sender. Live sending requires your own webhook. |
| Live services and original deployment | Source for Level-2, PostgreSQL, ClickHouse, and scheduled services is included. End-to-end validation of live data, notification delivery, and the full deployment is pending. |

~~~sh
python -m pip install pytest
python -m pytest -q tests
~~~

## Source map

| Directory | Purpose |
| --- | --- |
| [ashare_assistant](ashare_assistant/) | Command-line entry point, demo, and data adapters |
| [core](core/) | Market data, regime detection, strategy weights, risk, replay, and queuing |
| [trade_review](trade_review/) | Signal and execution reconciliation, fees, and P&L |
| [youzi](youzi/) | Market sentiment, event scanning, paper records, and strategy research |
| [services](services/) · [sql](sql/) | Market services, briefings, execution records, and database schemas |
| [workflow](workflow/) · [scheduled_push](scheduled_push/) | Workflows and schedules |

The [historical architecture notes](docs/ARCHITECTURE.md) describe the original deployment. Use this README for setup and configuration of the public version.

## Feedback and license

Open a [GitHub Issue](https://github.com/tongxuanrui/ashare-trading-assistant/issues) with your OS, Python version, reproduction command, and error output. For input problems, a minimal anonymized example helps.

The source code is available under the [MIT License](LICENSE).
