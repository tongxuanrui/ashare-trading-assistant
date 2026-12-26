# A-Share Trading Assistant · Stock Screening and Trade Review

**Screen your watchlist, see why each stock qualified and reconcile the results with your trades.**

This open-source stock screener for China A-shares offers three ways to work. Screen daily prices in a browser, examine Level-2 trades around the close, or plug team rules into a Python research workflow.

**[Download the ZIP](https://codeload.github.com/tongxuanrui/ashare-trading-assistant/zip/refs/heads/main)**, extract the entire folder and open **`start.html`**. The browser interface is in Chinese. Use the fictional examples or import your own CSV files locally. No Python installation, login or uploads required for the browser tools.

[Personal watchlist](#personal-watchlist) · [Research](#research) · [Teams and developers](#teams-and-developers) · [Features](#features) · [简体中文](README.md)

## Personal watchlist

**Three stocks gained 4%. Why did only one qualify?** In 个人选股, expand a row to inspect trading volume and moving averages.

![Offline watchlist with four fictional stocks and one match](docs/images/start.png)

Two stocks meet the moving average rule. Their volumes are **1.80×** and **1.20×** the average of the preceding five sessions. Clear the volume filter (放量上涨) and the second stock qualifies too.

Download the template (下载模板), fill in each ticker, trading date, closing price and volume, then choose 导入日线 CSV. Include at least **20 trading days** per stock for both checks. No Level-2 data or external scoring service required.

[Daily CSV](examples/watchlist.csv) · [Format and calculations](docs/guide.md#import-daily-prices) · [Trade review video](#trade-review-video)

## Research

**Did net buying persist into the close?** In 专业研究, 13 fictional trades show ¥6 million in net buying overall. Net selling of ¥4 million in the first of the final two five-minute windows outweighs net buying of ¥2 million in the second. The final ten minutes show **¥2 million in net selling**.

Choose 导入逐笔 CSV to examine your own trades for one stock on one date. Each trade needs an aggressor side. If either window is empty the combined result is marked incomplete. The four linked reports use independent examples.

[Research preview](docs/images/closing.png) · [Trade template](examples/closing.csv) · [Market sentiment](#market-sentiment-and-a-fading-open) · [Stock report](#single-stock-report)

## Teams and developers

**Which stocks would a new team rule exclude?** In 企业与开发者 three samples pass the base screen. Only B (乙) beats its industry and shows net buying in the last ten minutes. Clear the second condition to see who returns.

Use Python 3.11 or later in the project root. The second command reproduces the three-stock example. The third runs a separate snapshot through the batch interface with an industry benchmark.

~~~sh
python -m pip install -r requirements.txt
python -m examples.team_screen
python -m examples.team_batch --input examples/stock.json --industry examples/industry.csv
~~~

[Batch JSON](examples/team_batch.py) includes the base decision, rule versions, team verdict, review reasons and missing evidence. The sample outperformed its industry but saw net selling near the close, so it only passed the base screen (仅通过初筛).

[Team preview](docs/images/team.png) · [Screen your own batch](docs/guide.md#batch-screening) · [Team integration](#team-integration)

### Data requirements

- **Daily screens** use a local CSV. With your own Tushare credentials you can also [query daily bars](docs/guide.md#market-data-and-notifications) and map the output to the template.
- **Trade analysis** works with local files. The [Level-2 modules](services/level2/) handle trades, orders and depth snapshots. Live use requires your own compatible feed, storage and end-to-end verification.
- **Four base checks** require compatible V5.2 scores and money flows. The original scoring engine is not published. Teams can independently reuse [opening checks](docs/guide.md#build-a-market-assistant) or [trade reconciliation](docs/guide.md#connect-reconciliation-to-your-system).

## Market sentiment and a fading open

Open the first report under 专业研究. The fictional example separates observations by the time they became available.

- **Before trading.** Both scenarios had 40 limit-up stocks at the last close. Of ten stocks previously on consecutive limit-ups, five continued in one scenario and two in the other. With the other inputs fixed, the stage changes from strengthening to cooling.
- **After the opening auction.** The stock opens at ¥10.40, up 4% from the previous close of ¥10.00. That is 3.70% below the last best bid before 09:20. Auction volume is 4% of the previous session’s total. Both auction warnings trigger.
- **At 10:00.** The price is ¥10.10, up 1% from the prior close but down 2.88% from the open. Expand the final panel to see what happened at the close.

![The same headline count can conceal different continuation rates. Auction warnings and subsequent prices are separate.](docs/images/opening.png)

The report compares observed prices. It does not predict the stock’s close.

[How sentiment, themes and sectors differ](docs/guide.md#short-term-sentiment-and-sector-strength) · [Connect the example to your assistant](docs/guide.md#build-a-market-assistant)

## Features

| Research question | What you can check |
| --- | --- |
| Is short-term sentiment improving? | [Compare limit-up counts, streak length and continuation rates](docs/guide.md#short-term-sentiment-and-sector-strength). Review the average move of yesterday’s limit-up stocks and how often stocks failed to hold the limit. |
| Which stocks lead a theme? | [Rank stocks within a theme](youzi/scanner/leader.py) by streak, bids at the limit, timing and reopenings. Independently [check sector flows](core/market_hierarchy.py) for concentration in a few names. |
| Which stories deserve a closer look? | Deduplicate supplied headlines by date and title, retain sources and use keywords to find [industries mentioned in several stories](services/news/sector_hotspot.py). |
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
<summary>How the five Python watchlist screens work</summary>

- **Volume breakout** looks for a daily gain above 2% and volume above 1.5 times the five-day average. A new price high is not required.
- **Bullish moving averages** requires the five-day average close to exceed the ten-day average, which must exceed the twenty-day average.
- **Oversold rebound** looks for a close below 95% of the twenty-day average and RSI below 40. A rebound is still unconfirmed.
- **Sector leaders** ranks industries by average return within the watchlist and selects stocks beating their industry average in the top three industries.
- **Accumulation** looks for net inflows above ¥10 million over three days while the sum of the three daily percentage changes stays below 5%.

[Source](core/stock_picker.py) · [Data requirements](docs/guide.md#what-your-team-supplies)

</details>

The browser supports daily screening and trade flow checks. See the [data requirements](docs/guide.md#what-your-team-supplies) for the Python modules. The public project covers short-term screens and medium-term trend tracking. It has no separate long-term stock selection workflow.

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

Use Python 3.11 or later from the extracted project root. Substitute `python3` if needed. The opening example uses only the standard library.

~~~sh
python -m examples.opening_review
~~~

Install dependencies for the screening and stock report examples.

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

**Start with a question your assistant should answer every day.** Flag stocks after the auction, compare prices at 10:00 and append the closing result later. Keep an existing watchlist or build your own. The [offline example](examples/opening_review.py) produces JSON for a dashboard or chat assistant. Connect your own feeds, scheduler and conversational model.

1. **Adapt a rule.** Replace either condition in the [Python example](examples/team_screen.py). Keep the original candidates and reasons, and version each new rule.
2. **Compare results.** Run both versions on the same universe at the same cutoff. Track review time, exclusions, missed opportunities and later performance against a benchmark. Report simulated results and actual trading outcomes separately.
3. **Integrate daily work.** Add [news deduplication](core/news_event_store.py), [turnover checks](core/market_crosscheck.py) and [scheduled tasks or Feishu notifications](docs/guide.md#market-data-and-notifications). Configure feeds, scheduling and bots separately.

[Custom strategies](docs/guide.md#custom-strategies) · [Architecture](docs/guide.md#architecture) · [Replay a signal](docs/guide.md#replay-a-signal) · [Research scope](docs/guide.md#historical-research-and-evidence)

## Trade review video

In this 86-second Chinese walkthrough, a ¥1,000 purchase and ¥1,030 sale yield ¥27.50 after ¥2.50 in costs. See how to find missing fills and import your own CSV files.

https://github.com/user-attachments/assets/c40d8de7-c32f-4c10-bc02-45c19273dd41

<details>
<summary>Trade reconciliation screenshot and command</summary>

Open the last report under 专业研究 to preview the example. With Python installed, double-click `start-demo.cmd` on Windows or run the following command from the project root.

~~~sh
python -m ashare_assistant demo --review-only --html var/sample-review.html
~~~

Open `var/sample-review.html` to compare the [fictional signals](examples/signals.csv) against [broker receipts](examples/receipts.csv).

![One verified closed trade and one missing receipt](docs/images/review-demo.png)

[Full demo](docs/guide.md#full-demo)

</details>

For research only. The examples place no orders. Historical performance does not guarantee future returns. The project offers no investment advice or return guarantees.

[Tests](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml) · [MIT license](LICENSE) · [Report issues](https://github.com/tongxuanrui/ashare-trading-assistant/issues) with fictional data only. Remove account numbers, secrets and trade records.
