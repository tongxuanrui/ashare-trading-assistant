<h1 align="center">A-Share Trading Assistant</h1>

<p align="center"><strong>Open-source screening and trade review for short-term setups and medium-term trends in China’s A-share market</strong></p>

<p align="center">
  <a href="#how-zhenbaodao-screens-stocks">Zhenbaodao</a> ·
  <a href="#quick-start">Run the example</a> ·
  <a href="#integrate-with-your-research-workflow">Team integration</a> ·
  <a href="README.md">简体中文</a>
</p>

Several stocks on your watchlist strengthened today. **Which ones warrant a closer look, and which still need confirmation from trading flows?** Run repeatable screens to narrow the list, keep the evidence behind each candidate and review what happened after the signal.

| Research task | Modules you can reuse |
| --- | --- |
| Short-term screening | Scan a watchlist for [volume breakouts, oversold conditions and sector leaders](core/stock_picker.py). Explore [opening auctions and market themes](youzi/). |
| Medium-term trend research | Screen for [bullish moving averages and accumulation](core/stock_picker.py) and track how the candidate list changes between sessions. |
| Candidate confirmation | [Zhenbaodao](core/channel_b_scanner.py) ranks candidates using score trends, price position and two flow checks. A [separate watchlist](core/zb_early_observation.py) captures some near misses. |
| Signal review | [Review subsequent price changes](docs/guide.md#replay-a-signal) and [reconcile broker receipts](docs/guide.md#check-fills-and-fees). Keep price changes separate from actual net P&L. |

## How Zhenbaodao screens stocks

Two fictional stocks have identical scores over three sessions, rising from 61 to 63 to 66. Both pass the price and daily flow checks. Large orders in the tick data tell a different story.

- **Sample A (甲) qualifies for the confirmed AB list.** Large-order flow confirms the other checks.
- **Sample B (乙) goes on the early watchlist.** It lacks confirmation from large orders and stays off the confirmed list.

The example also covers a price outside the allowed range and a missing day of flow data. All samples are synthetic and intended for research.

## Quick start

Use Python 3.11 or later. [Download the source ZIP](https://codeload.github.com/tongxuanrui/ashare-trading-assistant/zip/refs/heads/main) and extract it, or clone the repository. Run these commands from the project root. Use `python3` on macOS or Linux if needed.

~~~sh
python -m pip install -r requirements.txt
python -m examples.zhenbaodao
~~~

After installation, the [example](examples/zhenbaodao.py) runs offline with supplied scores and flows. It prints a reason for each outcome in Chinese. Live screening requires a stock universe, quotes, tick data and scoring snapshots.

## Integrate with your research workflow

1. **Pilot one watchlist.** Choose a short-term or trend screen and prepare the historical inputs for your own universe. Zhenbaodao requires compatible V5.2 score snapshots. The original scoring engine is not in this repository.
2. **Connect your dashboard.** Show score changes, price position and flow evidence. Keep confirmed candidates separate from early observations and record the data date and strategy version for each run.
3. **Evaluate the pilot.** Compare manual screening time, review workload and missed candidates on the same universe. Study subsequent prices and use receipts for executed trades to check fees and P&L.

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
