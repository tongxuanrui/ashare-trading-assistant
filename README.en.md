<h1 align="center">A-Share Trading Assistant</h1>

<p align="center"><strong>Build your own multi-strategy screening and research workflow for China’s A-share market</strong></p>

<p align="center">
  <a href="#build-a-team-screen">Custom rules</a> ·
  <a href="#single-stock-report">Stock report</a> ·
  <a href="#quick-start">Run the examples</a> ·
  <a href="#integrate-with-your-research-workflow">Team integration</a> ·
  <a href="README.md">简体中文</a>
</p>

**Connect your watchlist and market data, combine existing screens and add your own rules.** Reuse flow analysis, signal review and broker reconciliation across research projects. Analysts can compare two versions to see which stocks a rule filtered out, why and how they performed later.

## Build a team screen

Short-term research can start with [volume breakouts, oversold rebounds or sector leaders](core/stock_picker.py), or [auction reversals and limit-up patterns](youzi/tactics/engine.py). For medium-term trends, start with moving averages. [Zhenbaodao](#how-zhenbaodao-screens-stocks) checks scores, price position and two measures of flow.

**An example.** Three stocks all rose 4% and passed the Zhenbaodao checks. The team only wants to review stocks that beat their industry and saw net buying in the final ten minutes.

- **A** beat its industry but saw ¥2 million in net selling at the close.
- **B** beat its industry and saw ¥1 million in net buying. It alone made the team list.
- **C** also saw ¥1 million in net buying, but its industry gained 5%.

Replace the two Python conditions in this [offline example](examples/team_screen.py) to test a different rule on fictional data. The original screen and review priority stay visible. Teams with their own signals can reuse historical review and trade reconciliation independently.

[Run the example](#quick-start) · [Integrate and evaluate custom rules](docs/guide.md#custom-strategies) · [Historical research and evidence](docs/guide.md#historical-research-and-evidence)

## Single stock report

**The sample stock passes all four checks. Why does it still warrant priority review?**

The fictional stock's score rose from 61 to 66, its price stayed near its 20-day moving average, and both flow checks passed. Net buying totaled ¥6 million for the day, yet **the final ten minutes saw ¥2 million in net selling**. The two most recent completed signals for this stock and strategy version returned **−1% and −3%** from the next open to the third trading day's close.

![Chinese stock report showing screening evidence on the left and selling pressure on the right.](docs/images/stock-report.png)

The report also explains **why research weights change**. In this example, the uptrend lifts the volume breakout weight from 1.00 to 1.38 and lowers mean reversion from 0.80 to 0.23. Market conditions drive those weights. Two consecutive nonpositive outcomes raise the review priority while preserving the original screen.

[Generate the full report](#quick-start) · [Use your own data](docs/guide.md#single-stock-report) · [Explore the flow rules](docs/guide.md#order-flow-and-distribution-risk)

## Research questions

| Question | Modules to reuse |
| --- | --- |
| Which stocks deserve a closer look? | [Breakouts, oversold rebounds and sector leaders](core/stock_picker.py) narrow the universe. Medium-term trend screens and [Zhenbaodao](#how-zhenbaodao-screens-stocks) provide additional context. |
| Can accumulation coincide with a flat price? | [Watch for quiet buying](services/hidden_accum_shadow.py) using turnover, price changes, net buying and smaller trades. Record groups for subsequent evaluation. |
| Does a strong open carry risk? | [Reversal screens](youzi/tactics/engine.py) and [auction risk rules](youzi/risk_scan.py) run independently. A stock can qualify and trigger a warning at the same time. |
| Is there selling into a spike? | [Compare price and flow](#intraday-spikes-and-distribution-risk), contrast submitted orders with executed trades and check short bursts of selling pressure. |
| Which signals hold up? | [Compare later lows and benchmark performance](core/ab_outcome_store.py). Separately [reconcile broker fills and fees](docs/guide.md#check-fills-and-fees). |

Integrate the modules individually. Market-wide live alerts require your own feed. Trade sizes and directions cannot establish investor identity or guarantee price support.

## How Zhenbaodao screens stocks

Two fictional stocks have identical scores over three sessions, rising from 61 to 63 to 66. Both pass the price and daily flow checks. Large orders in the tick data tell a different story.

- **Sample A (甲) qualifies for the confirmed AB list.** Large-order flow confirms the other checks.
- **Sample B (乙) goes on the early watchlist.** It lacks confirmation from large orders and stays off the confirmed list.

The example also covers a price outside the allowed range and a missing day of flow data. All samples are synthetic and intended for research.

## Intraday spikes and distribution risk

Two fictional stocks have risen from yesterday’s close of ¥10 to ¥10.40. Both gained 3.2% in the last minute. A list of top gainers would make them look alike.

- **A (甲) has buying behind the move.** The price is 1.96% above its 20-day moving average. Since the open, aggressive buys have exceeded aggressive sells by ¥15 million, including ¥8 million of net buying in large trades.
- **B (乙) is rising despite net selling.** The price is 9.47% above its 20-day average on a volume ratio of just 0.4. Net selling totals ¥15 million, including ¥8 million in large trades.

B triggers two independent flags for thin volume at an elevated price and possible distribution. **Switch only the large trades to ¥8 million of net buying and the flow label changes to possible accumulation. The volume warning remains.** These flags help researchers identify conflicting evidence. They cannot establish who traded or why.

[Compare four samples, rule thresholds and data requirements](docs/guide.md#how-to-read-a-sudden-price-rise)

## Quick start

Use Python 3.11 or later. [Download the source ZIP](https://codeload.github.com/tongxuanrui/ashare-trading-assistant/zip/refs/heads/main) and extract it, or clone the repository. Run these commands from the project root. Use `python3` on macOS or Linux if needed.

~~~sh
python -m pip install -r requirements.txt
python -m examples.team_screen
python -m ashare_assistant stock --input examples/stock.json --html var/stock-report.html
~~~

The terminal shows the three screening decisions. The last command separately generates the [fictional stock report](examples/stock.json). Open `var/stock-report.html` and expand the weights at the bottom to see what changed. Omit `--html var/stock-report.html` to get JSON for your dashboard.

Compare independent [order flow](docs/images/flow-review.png), [Zhenbaodao](examples/zhenbaodao.py) and [intraday spike](examples/intraday_rise.py) scenarios separately.

~~~sh
python -m examples.flow_review --html var/flow-review.html
python -m examples.zhenbaodao
python -m examples.intraday_rise
~~~

## Integrate with your research workflow

1. **Pilot one watchlist.** Choose a short-term or trend screen and prepare the historical inputs for your own universe. Zhenbaodao requires compatible V5.2 score snapshots. The original scoring engine is not in this repository.
2. **Compare two versions.** Track the baseline and the new rule separately. Save both lists, rejection reasons and timestamps to see which stocks the extra checks filtered out.
3. **Evaluate the pilot.** Measure time spent screening before and after integration. Freeze each candidate list, compare later lows and benchmark-relative performance for flagged and unflagged groups, then check actual fills separately.

The [historical replay code](services/zb_six_month_account_backtest.py) covers February through July 2026. Its older screening rules differ from the current implementation. The public repository omits the full market data, archived scores and verifiable monthly brokerage statements. Validate performance on your own data.

[Screening modules and integration requirements](docs/guide.md#screening-modules-and-integration-requirements) · [Architecture](docs/guide.md#architecture) · [Verification](docs/guide.md#verification)

## Trade review video

This **86-second Mandarin walkthrough** shows how to read a trade report, verify fees and import your own CSV files. For screening, run the [Zhenbaodao example](#quick-start).

https://github.com/user-attachments/assets/c40d8de7-c32f-4c10-bc02-45c19273dd41

<details>
<summary>Preview the reconciliation report and run it locally</summary>

On Windows, double-click `start-demo.cmd` after extracting the archive. Alternatively, run the following from the project root. This reconciliation demo needs only the standard library.

~~~sh
python -m ashare_assistant demo --review-only --html var/sample-review.html
~~~

Open `var/sample-review.html` to see how the [fictional signals](examples/signals.csv) match the [broker receipts](examples/receipts.csv).

![A trade with verified net profit and a signal with no matching receipt](docs/images/review-demo.png)

[Import your own data](docs/guide.md#use-your-own-data) · [Full review demo from the video](docs/guide.md#full-demo) · [Market data and notifications](docs/guide.md#market-data-and-notifications)

</details>

For research only. The examples place no orders and offer no investment advice or guarantees of returns.

[Automated tests](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml) · [MIT license](LICENSE) · [Report issues](https://github.com/tongxuanrui/ashare-trading-assistant/issues) with fictional data only. Remove account identifiers, credentials and transaction details.
