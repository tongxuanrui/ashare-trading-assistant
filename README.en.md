# A-Share Trading Assistant

**Screen a watchlist of Chinese A-shares, see why each stock qualified, and check what happened next.**

Use this open-source toolkit to research short-term moves and medium-term trends. Teams can plug in their own market data and rules, compare two versions of a screen and reconcile actual trades with broker records.

**[Download the ZIP](https://codeload.github.com/tongxuanrui/ashare-trading-assistant/zip/refs/heads/main)**, extract the entire folder and open **`start.html`** in a browser. The Chinese demo runs offline with fictional data. No Python installation, login or uploads required.

[Features](#features) · [Stock report](#single-stock-report) · [Use your own data](#use-your-own-data) · [Team integration](#team-integration) · [简体中文](README.md)

## Three stocks gained 4%. Why did only one make the list?

All three stocks passed the initial checks. Add two more conditions. Each stock must beat its industry and show net buying in the final ten minutes.

![A has late selling, C trails its industry and only B meets both conditions.](docs/images/start.png)

Uncheck the second filter in `start.html`. **A (甲) joins B (乙)** because A outperformed its industry, even though net selling reached ¥2 million in the last ten minutes. C (丙) still trails its industry, which gained 5%.

Open the three independent sample reports below the list to explore stock selection, buying pressure and actual trading costs. The filters only change the list.

## Features

| Research question | What you can check |
| --- | --- |
| Which short-term moves deserve a look? | Screen for gains on high volume, oversold stocks and stocks outperforming strong industries. Explore [opening auction patterns](youzi/tactics/engine.py) and [gap-up risk](youzi/risk_scan.py) separately. |
| Which stocks have been gaining strength? | Compare the 5-, 10- and 20-day average closing prices and check for sustained inflows. |
| Why did a stock qualify? | [Check the score trend, price, daily flows and large trades](docs/guide.md#four-screening-checks). Distinguish candidates, early observations, exclusions and incomplete data. |
| Does buying support a price spike? | [Compare stocks with identical gains](docs/guide.md#how-to-read-a-sudden-price-rise) for elevated prices on thin volume and selling in large trades. |
| Are buyers active while the price is flat? | [Compare turnover, buying and selling](docs/guide.md#order-flow-and-distribution-risk) across trade sizes. Look for differences between orders and executed trades. |
| What changed in a holding? | The [position monitor](core/position_monitor.py) checks concentrated selling, fading demand, losses relative to cost and declines from a peak. |
| How did previous picks perform? | [Replay days 1, 3 and 5](docs/guide.md#replay-a-signal), or [compare interim lows and benchmark returns](core/ab_outcome_store.py). Review earlier signals for the same stock and strategy version. |
| Do market conditions change the analysis? | Compare ten research weights across six market regimes. Poor outcomes flag signals for human review. Selection rules stay unchanged. |
| What was the actual profit or loss? | [Match signals to broker fills](docs/guide.md#check-fills-and-fees), calculate net results on closed trades and list missing receipts separately. |

<details>
<summary>How the five watchlist screens work</summary>

- **Volume breakout** looks for a daily gain above 2% and volume above 1.5 times the five-day average. A new price high is not required.
- **Bullish moving averages** requires the five-day average close to exceed the ten-day average, which must exceed the twenty-day average.
- **Oversold rebound** looks for a close below 95% of the twenty-day average and RSI below 40. A rebound is still unconfirmed.
- **Sector leaders** ranks industries by average return within the watchlist and selects stocks beating their industry average in the top three industries.
- **Accumulation** looks for net inflows above ¥10 million over three days while the sum of the three daily percentage changes stays below 5%.

[Source](core/stock_picker.py) · [Data requirements](docs/guide.md#what-your-team-supplies)

</details>

The browser demo covers sample filters and reports. Live analysis requires your own data, and real-time monitoring needs feeds and storage. The public project covers short-term screens and medium-term trend tracking. It has no separate long-term stock selection workflow.

## Single stock report

**Why review a stock that passed all four checks?** The fictional company’s score rose from 61 to 66, its price stayed near the 20-day average and both flow checks passed. Yet ¥6 million in net buying for the session included **¥2 million in net selling during the final ten minutes**. After the two previous signals, the stock fell 1% and 3% from the next open to the third trading day’s close.

![The stock report shows the four screening checks and closing selling pressure side by side.](docs/images/stock-report.png)

The report keeps the original selection reasons visible alongside the warnings. Trade sizes and directions can suggest accumulation or distribution. They cannot identify a trader or establish intent.

[Compare buying and selling](docs/images/flow-review.png) · [Review historical warnings and weights](docs/guide.md#single-stock-report)

## Use your own data

- **Reconcile trades.** [Import two CSV files](docs/guide.md#use-your-own-data) with signals and broker receipts. Python 3.11 or later is sufficient.
- **Analyze one stock.** Supply prices, scores and flows in the [sample format](examples/stock.json) and [generate a report](docs/guide.md#single-stock-report). A ticker or daily prices alone are insufficient.
- **Screen a watchlist.** [Supply the inputs for each strategy](docs/guide.md#what-your-team-supplies). The four checks require compatible V5.2 scores. The original scoring engine is absent from the public repository. Other screens work independently.

<details>
<summary>Run the examples with Python</summary>

Use Python 3.11 or later from the extracted project root. Substitute `python3` if needed.

~~~sh
python -m pip install -r requirements.txt
python -m examples.team_screen
python -m ashare_assistant stock --input examples/stock.json --html var/stock-report.html
~~~

The second command selects only B (乙). The last creates a separate stock report at `var/stock-report.html`. Replace the path after `--input` with your own file. Omit `--html var/stock-report.html` for JSON.

To compare buying pressure, the four checks and intraday spikes, run these examples separately.

~~~sh
python -m examples.flow_review --html var/flow-review.html
python -m examples.zhenbaodao
python -m examples.intraday_rise
~~~

</details>

## Team integration

**Already have a model?** Reuse stock analysis, historical reviews or trade reconciliation independently. To build a custom screen, start with the two filters in the demo.

1. **Adapt a rule.** Replace either condition in the [Python example](examples/team_screen.py). Keep the original candidates and reasons, and version each new rule.
2. **Compare results.** Run both versions on the same universe at the same cutoff. Track review time, exclusions, missed opportunities and later performance against a benchmark. Report simulated results and actual trading outcomes separately.
3. **Integrate daily work.** Add [news deduplication](core/news_event_store.py), [turnover checks](core/market_crosscheck.py) and [scheduled tasks or Feishu notifications](docs/guide.md#market-data-and-notifications). Configure feeds, scheduling and bots separately.

[Custom strategies](docs/guide.md#custom-strategies) · [Architecture](docs/guide.md#architecture) · [Historical research and evidence](docs/guide.md#historical-research-and-evidence)

## Trade review video

In this 86-second Chinese walkthrough, a ¥1,000 purchase and ¥1,030 sale yield ¥27.50 after ¥2.50 in costs. See how to find missing fills and import your own CSV files.

https://github.com/user-attachments/assets/c40d8de7-c32f-4c10-bc02-45c19273dd41

<details>
<summary>Trade reconciliation screenshot and command</summary>

Open the last report in `start.html` to preview the example. With Python installed, double-click `start-demo.cmd` on Windows or run the following command from the project root.

~~~sh
python -m ashare_assistant demo --review-only --html var/sample-review.html
~~~

Open `var/sample-review.html` to compare the [fictional signals](examples/signals.csv) against [broker receipts](examples/receipts.csv).

![One verified closed trade and one missing receipt](docs/images/review-demo.png)

[Full demo](docs/guide.md#full-demo)

</details>

For research only. The examples place no orders. Historical performance does not guarantee future returns. The project offers no investment advice or return guarantees.

[Tests](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml) · [MIT license](LICENSE) · [Report issues](https://github.com/tongxuanrui/ashare-trading-assistant/issues) with fictional data only. Remove account numbers, secrets and trade records.
