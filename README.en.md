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
python -m ashare_assistant demo --html var/demo-review.html
~~~

Open `var/demo-review.html` in your browser to view the Chinese-language report. The demo runs offline with synthetic data. Run `python -m ashare_assistant demo` for JSON output. Use `python3` in place of `python` where required. If your system blocks global package installation, run `python -m venv .venv` first. Then use `.\.venv\Scripts\python.exe` on Windows or `.venv/bin/python` on macOS or Linux in place of `python` for installation and subsequent commands.

![Offline demo showing verified P&L, a signal awaiting receipts, and its historical market review](docs/images/review-demo.png)

If you downloaded the earlier `v0.1.0` tag, use the current source ZIP above or run `python -m pip install six` for that tag.

| Report section | What the sample shows |
| --- | --- |
| Execution review | One trade has verified fills and fees and CNY 27.50 in net P&L. The other signal is still missing receipts. |
| Market snapshot | The regime scores 0.85 under the rules. The separate risk assumptions of 60% success probability and a 6% loss on failure give a medium rating. |
| Signal replay | The first, third and fifth subsequent closing prices in the sample are 2%, 4% and 6% above the signal close. |

## Use your own data

| Task | Input | Example |
| --- | --- | --- |
| Analyze the market and assess risk | [Market and risk snapshot JSON](examples/market_snapshot.json) | `python -m ashare_assistant market --input examples/market_snapshot.json` |
| Replay a historical signal | Signal date, its closing price, and [subsequent daily prices CSV](examples/historical_prices.csv) | `python -m ashare_assistant outcome --date 2026-01-05 --close 10 --prices examples/historical_prices.csv` |
| Reconcile executions and fees | [Signals CSV](examples/signals.csv) and [broker receipts CSV](examples/receipts.csv) | `python -m ashare_assistant review --signals examples/signals.csv --receipts examples/receipts.csv --html var/trade-review.html` |

Match the example CSV headers when preparing a broker export and add the corresponding `signal_id` to the execution records you want to reconcile. Replace the example paths with your files. Signal replay estimates market outcomes and trading costs from daily prices. Reconciliation checks actual fills and fees for one broker and one account per import. It uses `signal_id` to link records and reports when evidence is incomplete.

### Check fills and fees

Keep each optional `broker` and `account_alias` column consistent throughout the file. The receipts CSV needs a `signal_id` column. A blank value counts as an unmatched receipt.

Duplicate field aliases must agree. For example, `filled_qty` of 100 and `成交数量` of 500 stop the import with a source line number. Quantities of 100 and 100.0 count as equal.

- Enter `0` for a known zero fee and leave an unknown fee blank. Use ordinary decimal numbers or correctly grouped amounts such as `"1,030.00"` in CSV. A currency symbol alone or `"1,00"` stops the import and reports the line and field.
- A fills-only export is supported. If you include order snapshots for a signal and date, supply `order_id`, `order_qty`, `filled_qty` and `status`. One order on a given day can belong to only one signal. A side or quantity mismatch requires review, as do fills against rejected orders or orders with an unrecognized status. A partial fill followed by cancellation of the remainder is checked against the executed quantity.

The HTML report totals net P&L for closed trades with verified fills and fees. It shows receipt line numbers for review where available (`review_lines` in JSON) and includes both input file hashes.

### Read a market and risk snapshot

Provide `market.index_sh.change_pct`, non-negative `market.volatility` and all four counts in `market.market_breadth`. Missing or inconsistent required values stop the command before it emits weights. The `breadth_count` field totals advancing and declining stocks. The `confidence` field is a rule score (`rule_score`), with no win-rate calibration.

Each strategy has its own coefficient. Multiply its base weight by the market and strategy fit factors, then by `0.7 + 0.3 × rule score`. Clamp to 0.1–1.5 and round to two decimal places. In a downtrend, lowering the score from 1 to 0 reduces the moving-average strategy weight from 0.20 to 0.14. The weights need not sum to one.

Supply `risk.probability` as the assumed success probability and `risk.severity` as the loss fraction if the trade fails. Both are numbers from 0 to 1 inclusive. The JSON result echoes these assumptions as `success_probability` and `loss_fraction_if_failed`.

### Replay a signal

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
