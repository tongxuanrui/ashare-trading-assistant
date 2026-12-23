# A-Share Trading Assistant

**Match historical signals to broker records, check fees, and see which trades have enough evidence to calculate net profit or loss.**

This open-source tool runs locally for China's A-share market. Replay daily prices to see what happened after a signal. Reconcile fills to see what you actually traded and paid in fees. A separate market snapshot shows the market regime, strategy weights, and risk rating.

[Run offline](#quick-start) · [Use your own data](#use-your-own-data) · [Architecture](#architecture) · [Verification](#verification) · [简体中文](README.md)

[![Compatibility tests](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml/badge.svg?branch=main)](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml)
[![MIT License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

## Two signals, one verified trade

Check the numbers yourself with the fictional [signal ledger](examples/signals.csv) and [broker receipts](examples/receipts.csv).

| Signal | Broker records | Report |
| --- | --- | --- |
| `demo-closed` | Buy 100 shares at CNY 10.00 and sell all 100 the next day at CNY 10.30. The two commissions total CNY 2.00 and stamp duty is CNY 0.50. | CNY 30.00 gross profit, **CNY 27.50 net** after fees. |
| `demo-waiting` | No matching execution records. | The report flags the missing receipts and leaves net P&L blank. |

**Video · 1 min 26 s · Mandarin** · Generate a local report, check the fees, and switch to your own CSV files.

https://github.com/user-attachments/assets/c40d8de7-c32f-4c10-bc02-45c19273dd41

## Quick start

Use **Python 3.11 or later**. Once dependencies are installed, the demo works offline without a brokerage account, market data service, or notification setup.

~~~sh
git clone https://github.com/tongxuanrui/ashare-trading-assistant.git
cd ashare-trading-assistant
~~~

You can also [download the source ZIP](https://github.com/tongxuanrui/ashare-trading-assistant/archive/refs/heads/main.zip). Extract it and open a terminal in the directory containing `requirements.txt`.

~~~sh
python -m pip install -r requirements.txt
python -m ashare_assistant demo --html var/demo-review.html
~~~

Open `var/demo-review.html` in a browser. The report is in Chinese. Look for the verified net P&L at the top, then check each row under 成交对账 (execution review). Run `python -m ashare_assistant demo` for JSON output.

![Offline report with verified P&L, a signal awaiting receipts, and a separate historical replay](docs/images/review-demo.png)

Two independent examples appear in the same report.

- The **market snapshot** scores 0.85 under the rules. A 60% success probability and a 6% loss on failure give a medium risk rating.
- The **signal replay** uses the January 5 close as its baseline. The first, third, and fifth subsequent closes are 2%, 4%, and 6% higher. These price changes do not enter the trade's net P&L.

Use `python3` where required. If your system blocks global installation, run `python -m venv .venv` first. Use `.\.venv\Scripts\python.exe` on Windows or `.venv/bin/python` on macOS or Linux in place of `python` for installation and subsequent commands.

If you downloaded the earlier `v0.1.0` tag, use the current source ZIP above or run `python -m pip install six` for that tag.

## Use your own data

### Check fills and fees

Run reconciliation on the two example files first. Then replace the paths with your own files.

~~~sh
python -m ashare_assistant review --signals examples/signals.csv --receipts examples/receipts.csv --html var/trade-review.html
~~~

1. **Match the headers.** Use one broker and one account per import. Follow the formats in the [signal ledger](examples/signals.csv) and [broker receipts](examples/receipts.csv). Keep each optional `broker` and `account_alias` column consistent throughout the file.
2. **Link the records.** Include a `signal_id` column in the receipts CSV. A blank value counts as an unmatched receipt. If the entire receipt is missing, look up the signal and check the broker export.
3. **Record the fees.** Enter `0` for a known zero fee and leave an unknown fee blank. Use ordinary decimals or correctly grouped amounts such as `"1,030.00"` in CSV. A currency symbol alone or `"1,00"` stops the import and identifies the line and field.

**Try a missing fee.** Copy the receipts CSV. Clear the `0.50` in the `tax` column on line 3, keeping both commas. Point `--receipts` to the copy and rerun the command. The report flags missing stamp duty on line 3 and excludes this trade from verified net P&L. [See reconciliation tests](tests/test_review_validation.py)

Duplicate field aliases must agree. For example, `filled_qty` of 100 and `成交数量` of 500 stop the import with a source line number. Quantities of 100 and 100.0 count as equal.

You can import fills alone. If you include order snapshots for a signal and date, supply `order_id`, `order_qty`, `filled_qty` and `status`. One order on a given day can belong to only one signal. Conflicting sides, quantities, or order statuses require review. A partial fill followed by cancellation of the remainder is checked against the executed quantity.

Open `var/trade-review.html`. Verified net P&L includes only closed trades with verified fills and fees. The report shows receipt line numbers where available (`review_lines` in JSON) and the SHA-256 hashes of both inputs.

### Read a market and risk snapshot

Follow the [market snapshot JSON](examples/market_snapshot.json) format and replace the path after `--input`.

~~~sh
python -m ashare_assistant market --input examples/market_snapshot.json
~~~

Provide `market.index_sh.change_pct`, non-negative `market.volatility` and all four counts in `market.market_breadth`. Missing or inconsistent required values stop the command before it emits weights. The `breadth_count` field totals advancing and declining stocks. The `confidence` field is a rule score (`rule_score`), with no win-rate calibration.

Each strategy has its own coefficient. Multiply its base weight by the market and strategy fit factors, then by `0.7 + 0.3 × rule score`. Clamp to 0.1–1.5 and round to two decimal places. In a downtrend, lowering the score from 1 to 0 reduces the moving-average strategy weight from 0.20 to 0.14. The weights need not sum to one.

Supply `risk.probability` as the assumed success probability and `risk.severity` as the loss fraction if the trade fails. Both are numbers from 0 to 1 inclusive. The JSON result echoes these assumptions as `success_probability` and `loss_fraction_if_failed`.

### Replay a signal

Enter the signal date and its closing price, then supply [daily prices](examples/historical_prices.csv) for the period that follows.

~~~sh
python -m ashare_assistant outcome --date 2026-01-05 --close 10 --prices examples/historical_prices.csv
~~~

Daily prices must be positive and finite, with open and close inside the low-to-high range. Turnover must be finite and non-negative. Invalid values and duplicate dates stop the calculation. Zero first-bar turnover leaves estimated net return unset.

By default, `observation_dates` lists the bars used. The status is `pending` for no subsequent rows, `partial` for one to four and `complete` for five. Row counts alone cannot rule out missing sessions, so `calendar_verified` defaults to `false`.

Optionally supply an independent [calendar CSV](examples/trading_dates.csv) with a `trade_date` column covering the signal and at least the next five trading sessions. The tool compares each available date to your calendar and reports the first mismatch. The check relies on the accuracy of that calendar.

~~~sh
python -m ashare_assistant outcome --date 2026-01-05 --close 10 --prices examples/historical_prices.csv --calendar examples/trading_dates.csv
~~~

## Architecture

### Local analysis and trade review

~~~mermaid
flowchart TB
    subgraph inputs["Inputs · samples or your own files"]
        snapshot["Market and risk snapshot<br/>JSON"]
        prices["Signal date, closing price<br/>Subsequent daily prices CSV"]
        receipts["Historical signals CSV<br/>Broker execution records CSV"]
    end

    cli["ashare_assistant<br/>Parse arguments and route commands"]
    snapshot --> cli
    prices --> cli
    receipts --> cli

    subgraph analysis["Analysis and review modules"]
        market["Market and risk<br/>Detect regime and adjust weights<br/>Calculate risk level"]
        replay["Historical signal replay<br/>Validate daily prices<br/>Calculate outcomes and estimated costs"]
        review["Execution reconciliation<br/>Match signals and deduplicate fills<br/>Calculate fees and P&L"]
    end

    cli -->|market| market
    cli -->|outcome| replay
    cli -->|review| review
    market --> result["JSON output on the terminal"]
    replay --> result
    review --> result
~~~

The [CLI](ashare_assistant/__main__.py) selects the module for each subcommand. `demo` runs all three paths against sample data and demonstrates a turnover cross-check. `demo` and `review` can also export a [local HTML report](ashare_assistant/report.py).

| Module | Responsibilities and implementation |
| --- | --- |
| Market and risk | [Regime detection](core/market_state.py) drives [strategy weight adjustments](core/strategy_adjuster.py). [Risk assessment](core/risk_manager.py) uses the supplied success probability and loss fraction on failure. |
| Historical replay | The [outcome calculator](core/outcome_backfill.py) uses subsequent prices to calculate holding-window performance and estimate slippage and fees. |
| Execution reconciliation | The [review report](trade_review/review.py) links records by `signal_id`, counts duplicate and unmatched receipts, and records the SHA-256 hashes of both inputs. |

## Market data and notifications

~~~mermaid
flowchart TB
    subgraph feed["Optional · Tushare daily prices"]
        direction TB
        daily["daily command"] --> client["Tushare client"]
        client <-->|Query and response| api["Tushare API"]
        client --> quotes["Daily price JSON"]
    end

    subgraph delivery["Optional · Report delivery"]
        direction TB
        report["Local text report"] --> enqueue["queue · Write notification"]
        enqueue --> pending[("Local pending queue")]
        pending --> dispatcher["dispatch · Filter, deduplicate, and send"]
        dispatcher -->|Webhook| chat["Feishu or Lark"]
        dispatcher -.->|Retry explicit rejection| pending
        dispatcher -->|Uncertain receipt| held[("Manual check")]
        held -->|Confirmed missing| pending
        dispatcher -->|Retry limit reached| failed[("Failure archive")]
    end
~~~

- **Tushare daily prices.** Set `TUSHARE_TOKEN` in your terminal. Run `python -m ashare_assistant daily --code 000001.SZ --start 2026-01-05 --end 2026-01-12` to print daily prices as JSON.
- **Feishu or Lark.** Run `python -m ashare_assistant queue --input examples/research_report.txt` to queue a report in `var/notifications`. Set `OPENCLAW_FEISHU_WEBHOOK` and run `python -m ashare_assistant dispatch` when ready to send it.
- **Schedules.** Run `python -m ashare_assistant tasks` to list the original task schedule. Executing the scheduled services requires their corresponding data, storage, and notification settings. See the [environment variable examples](.env.example).

In the `dispatch` result, `sent` counts confirmed bot receipts, `unconfirmed` counts new uncertain deliveries and `awaiting_review` counts all outstanding ones. After an empty response or timeout, check the chat before using `resolve` to archive or requeue a message. See the [notification guide](docs/NOTIFICATIONS.md) for both commands. The review policy can also suppress market reports.

### Extension modules

| Existing module | Role and runtime dependencies |
| --- | --- |
| [Level-2 services](services/level2/) | Parse real-time quotes. Storage and queries require a configured data source. |
| [Database access](core/db/) · [SQL](sql/) | Provide data access and schemas for the signal ledger and receipt reconciliation. Set up PostgreSQL before enabling them. |
| [youzi research](youzi/) | Covers sentiment cycles, market events, strategy research, and paper records. Some research depends on Tushare or ClickHouse. |
| [Workflows](workflow/) · [Schedule configuration](scheduled_push/config.py) | Define pre-market, intraday, and post-market tasks. Running those tasks requires the relevant data and notification services. |

See the [extension guide](docs/EXTENSIONS.md) for the four analysis modules, local strategy table and optional news models. The legacy multi-factor backtest and multi-source news collector require adapters outside this distribution. See [Verification](#verification) for deployment status.

## Verification

**Local verification** · [Revision `602c244`](https://github.com/tongxuanrui/ashare-trading-assistant/commit/602c244ef5c0bb626af74d177d93be5f6fea609f) passed **193 tests** on Windows with Python 3.14 and the optional news dependencies. The suite covers missing fees, partial fills followed by cancellation, gaps in daily prices when using a calendar, and uncertain delivery receipts.

**Cross-platform checks** · [View GitHub Actions runs on main](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml?query=branch%3Amain). Each push schedules Python 3.11 and 3.14 tests on Windows, macOS, and Ubuntu.

| Area | Status |
| --- | --- |
| Offline demo and local commands | Verified from a clean source copy, including market analysis, replay, reconciliation, schedule listing, and queuing. |
| Notification dispatch | Queue and dispatch behavior tested with a simulated sender. Live sending requires your own webhook. |
| Live services and original deployment | Source for Level-2, PostgreSQL, ClickHouse, and scheduled services is included. End-to-end validation of live data, notification delivery, and the full deployment is pending. |

To run the full suite after installing the base dependencies, include the optional news dependencies.

~~~sh
python -m pip install pytest -r requirements-news.txt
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
