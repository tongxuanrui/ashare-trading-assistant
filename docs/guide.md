# Stock screening, trade review and integration guide

[Project home](../README.en.md) · [简体中文](guide.zh-CN.md)

Extract the ZIP and open `start.html`. The Chinese interface has three independent workspaces. The first two accept local CSV files. The third demonstrates team rules and provides a Python batch command. Importing daily prices never generates trade records.

[Daily prices](#import-daily-prices) · [Trade files](#import-trades) · [Batch screening](#batch-screening) · [Live feeds](#before-connecting-a-feed)

## Import daily prices

1. Open 个人选股 and reset the sample with 恢复示例. Only 晨光 qualifies. Clear 放量上涨 to include 远山. Expand any row to inspect both checks.
2. Choose 下载模板 and replace the [sample prices](../examples/watchlist.csv) with daily data. Save one record per stock and date as UTF-8 CSV. Preserve leading zeros and use positive closing prices and volumes with up to six decimal places. Keep volume units consistent. The name column is optional.
3. Choose 导入日线 CSV and check the cutoff date above the list. Clear 均线多头 to check only the volume rule.

~~~csv
code,date,close,volume,name
980001,2026-01-29,10.00,1020000,晨光样本
980001,2026-01-30,10.40,1800000,晨光样本
~~~

These two lines illustrate the format only. **Volume and price** requires a gain above 2% and volume above 1.5 times the average of the preceding five sessions. Supply at least six sessions. **Moving averages** requires the five-day average close to exceed the ten-day average, which must exceed the twenty-day average. Supply at least twenty sessions. Both checks run locally without V5.2 scores, a database or tick data.

A displayed `>2.00%` or `>1.50 倍` means the unrounded value clears the threshold. Equality fails the check. Both import pages flag files dated later than today in Beijing and still let you explore simulated data.

The cutoff is the most recent date in the file. The 20-session chart shows only consecutive closes after the most recent gap. A missing latest close leaves the chart blank. Gaps against other stocks in the same file can prevent a check. Verify the calendar and adjustment method yourself, since gaps shared by all stocks are invisible. The daily screen accepts up to 500 stocks. Both imports accept up to 2 MiB and 50,000 records per file. A failed import clears the prior results.

## Import trades

Open 专业研究, download the [trade template](../examples/closing.csv) and map one stock on one date to this format.

~~~csv
code,date,time,id,side,amount
000000,2026-01-08,14:50:00,DEMO12,S,4000000
000000,2026-01-08,14:56:45,DEMO13,B,2000000
~~~

- Supply a unique execution ID and Beijing time between 09:30:00 and 11:30:00 or between 13:00:00 and 15:00:00, inclusive.
- `side` is the aggressor side supplied by the feed. B means buy, S means sell. Verify unknown sides before importing. Supply `amount` in yuan with up to two decimal places.
- The page calculates net buying across the file and for trades of at least ¥300,000. The first closing window starts at 14:50 and excludes 14:55. The second includes both 14:55 and 15:00. Without records in both windows the combined value is marked incomplete. Offsetting flows can produce zero.

These two records alone show ¥2 million in net selling. The full sample shows ¥6 million in net buying, with the same closing result. The browser does not infer missing trades. The linked reports use fixed examples. Your own [stock report](#single-stock-report) also needs scores, prices, money flows and quality fields.

## Batch screening

Use Python 3.11 or later in the directory containing `ashare_assistant` and `examples`.

~~~sh
python -m pip install -r requirements.txt
python -m examples.team_screen
python -m examples.team_batch --input examples/stock.json --industry examples/industry.csv
~~~

The first example matches the three stocks in 企业与开发者. The batch command uses a separate snapshot. Prepare one [JSON snapshot](../examples/stock.json) per stock and list the paths after `--input` separated by spaces. Use unique stocks at one cutoff date. Set `synthetic` to identify demo snapshots and keep them separate from real ones.

Supply an [industry CSV](../examples/industry.csv) with `date,code,change_pct`. Match the stock code to its **industry** change on the same day. Enter `3` for a 3% gain. A missing match or blank change yields 待补数据 (needs data). Zero means the industry was flat. Duplicate keys stop the batch.

- Read `results` in `team-screen-v1`. The example passes the base checks (符合 AB 条件) but only qualifies for the base list (仅通过初筛) and requires review (优先复核). Inspect `checks` and `missing` for failed rules and gaps.
- Adapt [team_screen](../examples/team_screen.py) and change `team_version`. Retain `base_version` and `base_reason` so comparisons use the same point-in-time evidence.
- Supply compatible V5.2 scores for the four base checks. Teams with existing screens can independently use [opening checks](#build-a-market-assistant) or [trade reconciliation](#connect-reconciliation-to-your-system).

## Before connecting a feed

The browser reads local files. For live use supply authorized data, dependencies and storage. Compare anonymized samples with manually verified totals before scheduling runs.

- [Tushare daily bars](#market-data-and-notifications) return JSON. Keep six digits for the symbol and convert the date to `YYYY-MM-DD`. Map the closing price and volume to `close` and `volume`.
- The [Level-2 service](../services/level2/l2_nats_service.py) decodes trades, orders and depth snapshots. Check the [subscription settings](../core/nats_config.py), watchlist and provider format. The defaults subscribe to trades and orders. Recent records can use PostgreSQL and historical queries can use ClickHouse. The base installation does not set up all clients or tables.
- The [Level-2 validator](../services/level2/stock_validator.py) compares flow and large-trade statistics. Counters reset at the Beijing day boundary. If the monitors disagree, restore missing trades or rebuild both from the same records. Pass `last_update` or `timestamp` with dictionary snapshots. When both trade and receipt times are available, the earlier time determines freshness. Without any timestamps the validator assumes a current snapshot and cannot verify its age.
- The [intraday trade query](../core/core_pool_opportunity_monitor.py) counts only trades executed and recorded by the scan time. Historical scans also require quote snapshots from that time. The live quote API cannot reconstruct them.

Use `python3` if needed. Trade reconciliation works with the standard library. Full reports need the project dependencies.

[Build a market assistant](#build-a-market-assistant) · [Stock screening](#screening-modules-and-integration-requirements) · [Intraday spikes](#how-to-read-a-sudden-price-rise) · [Import receipts](#use-your-own-data) · [Reconciliation API](#connect-reconciliation-to-your-system) · [Review demo](#full-demo) · [Architecture](#architecture) · [Verification](#verification)

## Screening modules and integration requirements

### Build a market assistant

Suppose you have a watchlist and a feed. At 10:00 you want to know which stocks opened higher and then weakened, and what the opening auction showed. Run the [fictional walkthrough](../examples/opening_review.py) with the Python standard library.

~~~sh
python -m examples.opening_review
python -m examples.opening_review --html var/opening.html
~~~

The first command prints JSON. The second writes the same walkthrough available from `start.html`. For your own feed, call the functions from Python in the project root.

~~~python
from examples.opening_review import observe_price, review_open
from youzi.emotion.cycle_dashboard import classify_stage

metrics = dict(limit_up_count=40, max_height=3, promotion_rate=0.20,
               money_effect=0.01, break_rate=0.20)
stage, reasons = classify_stage(metrics)
auction = review_open(previous_close=10, opening=10.40,
                      indicative_price=10.80, auction_share=0.04)
at_1000 = observe_price(previous_close=10, opening=10.40, price=10.10)
print(stage, auction["warnings"], at_1000)
~~~

The example returns 退潮 (cooling) and both auction warnings. At 10:00 the price is 1% above the prior close and 2.88% below the open. The stage describes a group of stocks. The other functions examine one stock.

| When to call | What to supply | What to retain |
| --- | --- | --- |
| Before the open | Completed figures from the previous session | Market stage and reasons. Mark missing comparisons explicitly. |
| After the auction | Previous close, open, last best bid before 09:20 and auction volume divided by previous daily volume in matching units. Use `0.04` for 4%. | Both warnings require a gap above 2%. `price_fade` requires a drop of more than 3% from the reference bid. `heavy_volume` requires a share above 3%. For a missing bid or volume share pass `None`. That flag stays unknown. |
| Intraday, then after the close | Previous close, opening price and price as of the observation | `vs_previous_close_pct` and `vs_open_pct` use percentage changes, so `1.0` means +1%. Append the close without overwriting the morning snapshot. |

Store the symbol, trading date, observation time, source and rule version with each record. A 10:00 answer may use only observations available by 10:00. Your own dashboard or chat assistant can display both price changes and the reasons. Supply your own model, scheduling and feeds. The demo sends no notifications and calls no model.

[Live auction collection](../youzi/micro/auction.py) requires quote snapshots and prior volume. The [risk scanner](../youzi/risk_scan.py) and demo share the same two checks. An empty legacy alert list may reflect absent inputs. A few prices cannot establish a continuous decline. The separate [pre-open prototype](../core/opening_predictor.py) concerns the market as a whole. It needs external news, a history cache and an adapter for the current sentiment response format. The example does not use it.

### Short-term sentiment and sector strength

[The short-term cycle](../youzi/emotion/cycle_dashboard.py) uses closed sessions to label a freeze, cooling, peak, strengthening, start or an unclear sideways market. The index and breadth rules that adjust research weights and the news sentiment service run independently.

- **Continuation rate** is the fraction of stocks on at least two consecutive limit-ups that close at the limit again the next session. With fewer than three such names, the daily calculation switches to the previous session’s first-time limit-ups. Label that change in the denominator.
- **Average follow-through** measures the next session’s average percentage move for prior limit-up stocks with data. `0.01` means +1%. Check coverage. This metric describes stocks. Account returns require separate evidence.
- **Failed limit-ups** are stocks that hit the limit but failed to hold it at the close. In the example, 10 failures and 40 closing limit-ups give a rate of 20%. This provides context only. Check the source because a failed lookup can also return zero.
- **Compare stages.** Hold the longest streak at three sessions, the limit-up count at 40 and average follow-through at 1%. A continuation rate of 50% qualifies as strengthening and 20% as cooling. A missing `promotion_rate` or `money_effect` produces insufficient data. An empty daily limit-up list produces no data.

[Sector flows](../core/market_hierarchy.py) compare inflow days, rank, concentration and [the share of stocks with net buying in large trades](../core/l2_daily_features.py). Sixteen out of 25 means 64% by flow, independent of how many prices rose. [Within-theme ranking](../youzi/scanner/leader.py) compares limit-up stocks by streak, resting bid amount, first limit time and reopening count.

[Deduplicate supplied news](../core/news_event_store.py) and [identify recurring topics](../services/news/sector_hotspot.py) by keyword. External news uses `REALTIME_NEWS_API_KEY`. An optional [text sentiment service](../services/emotion/emotion_client.py) needs a separate `EMOTION_API_URL` and `EMOTION_API_KEY`. Keep the two credentials separate. Offline samples need neither. Treat missing news as unknown.

### Custom strategies

Keep your existing selection model and use the review and reconciliation modules independently. To start from the included rules, pick a screen and add your own conditions downstream.

| Research goal | Existing components | What your team supplies |
| --- | --- | --- |
| Short-term setups and medium-term trends | [Watchlist screens](../core/stock_picker.py) for volume breakouts, moving averages, oversold rebounds, sector leaders and accumulation patterns | Universe, daily data and industry data. Combine lists while preserving each reason for inclusion. |
| Auction and limit-up behavior | [Reversals, first limit-up follow-through and second limit-up leaders](../youzi/tactics/engine.py) and [auction warnings](../youzi/risk_scan.py) | Historical auction and limit-up records. Keep warning flags alongside candidates. |
| Persistent buying | [Four screening checks](../core/channel_b_scanner.py), [trend monitoring](../core/ch_trend_reserve.py) and [accumulation research](../services/hidden_accum_shadow.py) | Adjust observation rules and compare outcomes across industries, dates and versions. |
| Review an internal strategy | [Same-stock signal history](../ashare_assistant/signal_review.py), [market weights](../ashare_assistant/market_context.py) and [broker reconciliation](#check-fills-and-fees) | Keep your selection logic and reasons. Reuse the Python functions or the CSV reconciliation command. |

**Try a second screen.** Install the base dependencies, then run this command from the project root.

~~~sh
python -m examples.team_screen
~~~

The [example](../examples/team_screen.py) calls `build_stock_report` and passes each report to `team_screen`. It matches the industry change by date and stock code, using `3` for a 3% move. The team requires both industry outperformance and net buying in the final ten minutes. A passes only the first condition, C only the second and B passes both. Missing industry data or an unreliable trade snapshot leaves the result pending.

Copy the example and replace the conditions in `checks`. Assign a new `team_version` and retain `base_version` and `base_result`. Compare the two lists at the same cutoff. Collect new outcomes under the team version and keep the original strategy's history separate. [Tests](../tests/test_team_screen.py) cover date mismatches, boundary cases, stale data and historical warnings.

The `stock` command always explains the four checks on one stock. Changing `version` only changes the history group. Teams extend the logic in Python. The ten research weights are calculated separately from the five implemented watchlist screens and do not automatically reorder candidates. See [data requirements](#what-your-team-supplies).

### Single stock report

Start with the [fictional snapshot](../examples/stock.json). Generate a standalone Chinese HTML page or print the same evidence as JSON for your own dashboard.

~~~sh
python -m pip install -r requirements.txt
python -m ashare_assistant stock --input examples/stock.json --html var/stock-report.html
python -m ashare_assistant stock --input examples/stock.json
~~~

**Read the conflicting evidence.** In `var/stock-report.html` the stock passes the score, price and two flow checks. Despite net buying for the day, ¥4 million of selling in one five-minute window was only partly offset by ¥2 million of buying in the next. The latest completed signal ended 3% below the next open and dipped 6% below it along the way.

**Connect your watchlist.** Save one closing snapshot per stock and retain each report by `code`, `date` and `version`. Change the version when the rules change. Use `YYYY-MM-DD` dates and yuan for prices and amounts. Enter `4` for a 4% change. Set `synthetic` to `false` for real inputs. Replace sample history, intraday totals and market data together. Check any nested stock identifiers, dates, versions and synthetic flags against the snapshot.

| Input | Fields to supply |
| --- | --- |
| Identity and `history` | Six-digit code, name, date, version, close, 20-day moving average and daily percentage change. Supply the last three trading days in ascending order with compatible V5.2 scores, daily net flows and net flow from trades of at least ¥1 million. Use `null` for missing values or `[]` for no history. For weekday gaps, include `sessions` with the last three actual trading dates. |
| `intraday` | Session totals at the close for aggressive buys and sells, trades of at least ¥300,000 by side, transaction count, direction checks and mismatches, and feed age in seconds. Use the same trade source for both thresholds. Supply net amounts for the last two consecutive five-minute windows and the cumulative buy/sell order volume ratio. |
| `price_volume` and `market` | Volume ratio and independent net flow `net_mf` in yuan. Include the Shanghai index change, advancing, declining, limit-up and limit-down counts and volatility for market weights. Date all three market objects as of the report date. |
| `previous_signals` | Stock, version, signal date, first date the outcome was known (`known_on`), next trading day's open, third trading day's close and lowest price over those three sessions. Set `known_on` to `null` for pending results. Verify the trading calendar, suspensions and consistent price adjustments upstream. |

The last three rows are optional. The report identifies missing evidence. It does not fetch historical records or contact a broker. Display `selection.checks`, `review.reasons` and `review.missing` from the `stock-review-v1` output on your dashboard.

**Two independent updates**

- [Historical review](../ashare_assistant/signal_review.py) uses earlier signals for this stock and version with complete outcomes known by the cutoff. It deduplicates by signal date and shows the last ten. Two consecutive nonpositive outcomes or fewer than 55% positive outcomes in a full ten-signal window raise review priority. The thresholds come from the [shadow strategy monitor](../youzi/rules/supervisor.py). Here they apply to three-day price changes before costs, without assuming any fills.
- [Market context](../ashare_assistant/market_context.py) recalculates ten research weights across six regimes. Each row explains the change from its preset. The four screening checks stay independent. No model training, persistent parameter edits or orders occur. [Paper account drawdown and losing-streak controls](../core/portfolio_optimizer.py) operate separately.

**Try a controlled change.** In a copy of the sample, change `net_5m` to `5000000`. The ten-minute total turns positive while the historical alert remains. Then change `third_close` for December 15 from 9.70 to 10.50. The streak alert clears, but the sample is still too small for the rolling percentage. Screening and market weights remain unchanged in both runs. [See the tests](../tests/test_stock_report.py)

### Order flow and distribution risk

A stock reached its daily price ceiling yesterday but failed to hold it. Today it opens 4% higher. A colleague sees renewed buying. **What supports that interpretation, what could contradict it, and how would you check the result?**

#### How a candidate can also trigger a warning

These three fictional auction scenarios share the same prior-day setup, basic eligibility and 4% opening gap. Only the auction volume and the price change from the last best bid before 09:20 vary.

| Auction volume / previous day’s volume | Change from reference bid | Reversal candidate | Auction warnings |
| --- | --- | --- | --- |
| 2% | −1% | Yes | Neither rule triggered |
| 4% | −1% | Yes | High auction volume |
| 4% | −3.5% | No | High auction volume and price drop |

Look at the middle row. The [reversal screen](../youzi/tactics/engine.py) requires at least 1% of the previous day’s volume. With an opening gap above 2%, the [risk scan](../youzi/risk_scan.py) also flags volume above 3%. The last row triggers another warning for a drop exceeding 3%. Keep both modules’ outputs on the dashboard and mark missing auction prices explicitly.

#### Evidence of possible accumulation or distribution

| Research question | What the rule checks | What to verify |
| --- | --- | --- |
| Is there quiet buying? | [Accumulation study](../services/hidden_accum_shadow.py) assigns group B when turnover is below 0.8 times its historical average, net aggressive flow is positive, absolute daily change is below 1% and turnover is below 2%. Group A also requires net buying in small and medium trades above 1% of traded value. | Check liquidity, price position and exclusions separately. These are research groups with optional five- and ten-day follow-up. Neither automatically enters the confirmed list. |
| Are submitted buys turning into trades? | [Rule R-K10](../core/heuristic_engine/rules.yaml) flags a cumulative buy/sell ratio above 1.2 by submitted volume alongside a ratio below 0.8 by aggressive trade value. | The example uses observation mode. This discrepancy cannot establish cancellations or manipulation. |
| Is there selling into the rise? | [Flow classification](../core/force_analyzer.py) compares the daily move and total and large-trade flows. [Split-order checks](../core/split_detector.py) examine same-time clusters, concentrated selling at certain prices and average execution prices. | Check [price position](#how-to-read-a-sudden-price-rise) separately. Similar times and prices cannot establish common ownership. |

#### Who is buying and did prices hold?

1. **Compare large trades with the rest.** Assume a stock already qualifies for the [after-close radar](../youzi/rules/zhuli_radar.py). Trades of at least ¥1 million show ¥60 million in net buying while overall net selling totals ¥15 million. Other trades imply ¥75 million in net selling. A daily rise of 1% produces 主力承接抛压 and a fall of 1.1% produces 价跌主力吃. These are display labels. Trade size cannot identify an institution or retail investor.
2. **Check the recovery.** The [intraday diagnostic](../core/core_pool_opportunity_monitor.py) uses a separate ¥300,000 threshold. After ¥4 million of net selling, ¥4 million of net buying in the next five minutes merely cancels it out. ¥5 million turns the sum positive. The check also tests cumulative buy share, large-trade flows, daily gain, trade count, direction consistency and freshness. The candidate screen treats intraday data as context. Passing the check does not admit a stock or generate an order.
3. **Review later prices.** In a separate comparison, both stocks open at ¥10 the next day and close at ¥10.20 on the third trading day. Their lows are ¥9.96 and ¥9.40. The [price review](../core/ab_outcome_store.py) measures −0.4% and −6% from the same starting point. These figures describe price moves from the next open. They do not measure peak-to-trough drawdown or account P&L. A missing intermediate daily bar blocks evaluation.

Aggressive selling can also meet resting buy orders. Testing whether orders at a particular price were replenished would require reconstructing submissions, executions and cancellations at that level.

#### Pilot the workflow

After installing dependencies, run `python -m examples.flow_review --html var/flow-review.html` and open `var/flow-review.html`. The [Chinese report](images/flow-review.png) runs the existing grouping, order imbalance, distribution, radar label, recovery and price review functions on independent synthetic inputs. The auction comparison and split-order checks are separate. No database is required for this report.

Start with the reversal candidates. Save the symbol, timestamp, rule version, selection reasons, risk flags and missing fields at screening time. Compare flagged and unflagged candidates over the same period, keeping missing inputs separate. Track sample size, review time, subsequent lows and benchmark-relative changes to decide whether to retain the warning.

Wire the modules separately. The [radar log](../youzi/rules/radar_shadow.py) does not automatically retain every flow label. Store the fields needed for your evaluation. Recent tick lookups use `L2_PG_DSN`. Historical radar queries need `clickhouse-driver` and the environment variables `CLICKHOUSE_HOST`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD` and `CLICKHOUSE_DB`. Use read-only accounts and keep credentials out of the repository.

### Four screening checks

The code uses the project nickname “Zhenbaodao” (珍宝岛) for this screen. It applies to your stock universe. “AB candidate” in the command output means the stock passed all four checks.

1. **Score trend.** Over three trading days, scores never decrease. The last score exceeds the first and reaches at least 60. The input score is not a probability.
2. **Price.** The daily gain is at most 5% and the close is within 10% of its 20-day moving average. For deviations above 5% within this range the batch scanner subtracts five ranking points.
3. **Daily flows.** Net inflows are positive on at least two of three days and in total.
4. **Large trades.** For trades of at least ¥1 million each, the three-day net amount and at least two daily amounts must be positive.

A separate watchlist requires complete data, a latest score of at least 60, a qualifying price, at least one positive flow check and either the score trend above or a rebound of at least five points on the last day. Stocks passing all four checks go directly to the candidate list. Batch publication also checks eligibility.

The following example focuses on the initial screen. The three fictional stocks under 企业与开发者 in `start.html` already passed that screen and illustrate the next two filters.

Run `python -m pip install -r requirements.txt` and then `python -m examples.zhenbaodao` in the project root. Four fictional stocks share the same three daily scores and daily flows. Each comparison changes one input relative to A.

| Sample | What changes | Result |
| --- | --- | --- |
| A (甲) | Rising scores, price in range and both flow checks pass | Passes all four checks |
| B (乙) | Large orders in the tick data do not confirm the daily flow | Early watchlist only |
| C (丙) | Price too far from the 20-day moving average | Neither list |
| D (丁) | One missing day of tick data | Insufficient evidence for either list |

The [example](../examples/zhenbaodao.py) calls the existing rule functions. A [regression test](../tests/test_zhenbaodao_example.py) runs both scanners with the same synthetic inputs and checks membership. Live scans also check snapshot dates, data quality, quotes and eligibility. The demo supplies scores and writes no candidates to a database.

### How to read a sudden price rise

A stock is up 4% today. To investigate possible selling into strength, separate three questions. **How fast did it move just now? How far is it above its usual level? Have large trades been net buys or net sells since the open?** Each question needs different data.

After installing the dependencies, run the [offline example](../examples/intraday_rise.py) from the project root.

~~~sh
python -m examples.intraday_rise
~~~

All four fictional stocks closed at ¥10 yesterday and now trade at ¥10.40. Flow is the value of aggressive buys minus aggressive sells since the open, in millions of yuan. Total flow includes large trades.

| Sample | Last minute | Above 20-day average | Volume ratio | Total / large flow (¥m) | Flow label |
| --- | --- | --- | --- | --- | --- |
| A (甲) | 3.2% | 1.96% | 1.8 | +15 / +8 | Net buying in both groups |
| B (乙) | 3.2% | 9.47% | 0.4 | −15 / −8 | Possible distribution |
| C (丙) | 3.2% | 9.47% | 0.4 | −15 / +8 | Possible accumulation |
| D (丁) | 0.1% | 9.47% | 0.4 | −15 / −8 | Possible distribution |

**Compare B and D for speed.** B gained 3.2% in the last minute and triggered the anomaly screen. D gained only 0.1% in that minute on thin volume and missed the screen despite the same 4% daily gain. Their identical flow labels tell you nothing about when the rise occurred.

**Compare A and B for price and volume.** B is 9.47% above its 20-day average of ¥9.50. A volume ratio of 0.4 and net selling in both groups give the analyst a reason to investigate. A is closer to its average and has net buying in both groups.

**Compare B and C for large trades.** Only the large-trade direction changes. C has ¥15 million of net selling overall despite ¥8 million of net buying in large trades. That implies ¥23 million of net selling in the remaining trades. Keep both the possible accumulation label and the thin-volume warning visible on the dashboard.

#### What triggers each flag

| Question | Rule in this repository (trade flows in yuan) |
| --- | --- |
| [Sudden rise or unusual volume](../youzi/scanner/anomaly.py) | Feed-supplied price change ≥ 3% **or** volume ratio ≥ 2. The example uses one minute. A volume hit alone says nothing about speed. |
| [Elevated price on thin volume](../core/five_dimension.py) | A price more than 8% above the 20-day average and a volume ratio below 0.5 deduct three technical points. A separate warning fires when the price is more than 2% above that average and daily net outflow exceeds ¥10 million. |
| [Selling into a rise](../core/force_analyzer.py) | A daily gain > 3%, total flow < −3,000 and large-trade flow < −1,000 trigger 诱多出货 (possible distribution). A positive day with both flows negative that misses those thresholds triggers the weaker 疑似诱多 flag. Neither check uses speed or a moving average. |
| [Direction of large trades](../core/force_analyzer.py) | Negative total flow and large-trade flow > 1,000 trigger 洗盘吸筹 (possible accumulation). Total flow > 5,000 and large-trade flow > 2,000 trigger 主力共振买入 (net buying in both groups). Trade direction cannot establish trader identity or intent. |

**Align units and time windows.** The flow rules compare raw `net_amt` and `big_net_amt` inputs, supplied in yuan here. The [local tick aggregation](../core/l2_data_service.py) counts individual trades of at least ¥300,000 as large. The technical score takes a separate daily `net_mf` input in **units of ¥10,000**, +1,200 for A and −1,200 for the others. Both moving-average penalties require a positive price, a positive average and nonzero `net_mf`.

Check the session date, cutoff and missing fields before calling the flow classifier. Set `window_scope="full_session_cumulative"` explicitly. A declared 30-second window returns 数据窗口不足 (insufficient window). Omitting the field can still produce a label. A hard-coded `confidence` of 85 does not mean an 85% probability of distribution.

#### Checking for selling pressure after the spike

The [position monitor](../core/position_monitor.py) checks holdings separately and waits five minutes after each pass. It can miss brief changes between samples.

- **Last 30 seconds.** Aggressive sells must account for at least 60% of traded value. Both total and large-trade net selling must reach ¥3 million. For example, ¥4 million of buys and ¥8 million of sells give a 66.7% sell share. With ¥3.2 million of net selling in large trades, the rule fires. With ¥2.2 million of net buying in large trades, it stays quiet.
- **Two adjacent five-minute windows.** Both must pass trade-direction checks. If the aggressive buy share falls from at least 55% to at most 48% and current flow is negative, the monitor flags weakening demand. If current turnover is below 20% of the prior window, it only flags a low-volume pullback.

These modules run independently. The [default market-wide anomaly source](../youzi/data/sources.py) has no live feed. The example replaces only the feed. The four-check screen does not automatically run these checks. Record the event time, price speed, distance from the average, volume ratio, cumulative flows and short-term pressure separately, then [review subsequent prices](#replay-a-signal) over consistent horizons.

### What your team supplies

| Goal | Included code | Required inputs |
| --- | --- | --- |
| Short- and medium-term screens | [Watchlist screens](../core/stock_picker.py) for breakouts, bullish moving averages, oversold conditions, sector leaders and accumulation. | A PostgreSQL watchlist and the daily prices, quotes, industry data and flows used by each screen. |
| Intraday spikes | [Anomaly screen, cumulative flow labels and thin-volume flags](#how-to-read-a-sudden-price-rise). A separate monitor checks selling pressure on holdings. | Price speed with a defined period, volume ratio, previous close and latest price, 20-day average, daily flows and trade ticks with direction. The position monitor also requires positions and PostgreSQL tick data. |
| Confirmed candidates | [scan](../core/channel_b_scanner.py) filters and ranks stocks and returns score histories, price position and flow evidence. | A stock universe, trading calendar, quotes, [V5.2 snapshots](../services/v52_daily_snapshot.py), historical scores, Tushare flows, ClickHouse ticks and `clickhouse-driver`. The upstream scorer `tmp_screening_v5.2.py` referenced by the snapshot producer is absent from this repository. |
| Early watchlist | [scan_early_observations](../core/zb_early_observation.py) independently checks near misses. | Scores, daily flows and tick-derived daily features stored in PostgreSQL. Keep observations separate from confirmed candidates. |

**Pilot checks.** Fix the stock universe and data cutoff. Compare selections with a manual screen, investigate disagreements, and record screening time and review workload. Use [later prices](#replay-a-signal) only for subsequent evaluation to avoid look-ahead bias.

**Scope.** Five additional strategy names in `core/stock_picker.py` currently return empty lists. `scripts/stock_picker.py` only prints a static message. The trend screens and [single-stock analysis](../core/stock_analyzer_pro.py) are starting points for extensions. There is no standalone long-term screen. Evaluate live data integration, performance and production reliability separately.

## Use your own data

### Check fills and fees

Run reconciliation on the two example files first. Open `var/trade-review.html` and look for the fictional trade with CNY 27.50 in net profit. Then try your own files.

~~~sh
python -m ashare_assistant review --signals examples/signals.csv --receipts examples/receipts.csv --html var/trade-review.html
~~~

1. **Match the headers.** Use one broker and one account per import. Follow the formats in the [signal ledger](../examples/signals.csv) and [broker receipts](../examples/receipts.csv). Keep each optional `broker` and `account_alias` column consistent throughout the file.
2. **Link the records.** Include a `signal_id` column in the receipts CSV. A blank value counts as an unmatched receipt. If the entire receipt is missing, look up the signal and check the broker export.
3. **Record the fees.** Enter `0` for a known zero fee and leave an unknown fee blank. Use ordinary decimals or correctly grouped amounts such as `"1,030.00"` in CSV. A currency symbol alone or `"1,00"` stops the import and identifies the line and field.

Save your files as `signals.csv` and `receipts.csv` in the local `var` directory, which Git ignores by default. Both files accept UTF-8 and GB18030. Set codes and IDs to text in your spreadsheet to keep leading zeros.

| What to check | Example |
| --- | --- |
| Signal time | Set `observed_at` to a timestamp such as `2026-01-06T09:30:00+08:00`, including the `T` and time zone. Each `signal_id` must be unique in the signal ledger. Use the strategy version for `engine_version`. |
| Two fills for one order | Keep the same `order_id` and use a distinct `trade_id` for each fill. For a 100-share order filled in lots of 60 and 40, enter `60` and `40` in the two `filled_qty` cells. |
| Separate order and fill times | Use `trade_date` and `time` for the fill, for example `2026-01-06` and `09:35:00`. If you also provide `委托时间`, the order must be at or after the signal and at or before the fill on that trading day. |

~~~sh
python -m ashare_assistant review --signals var/signals.csv --receipts var/receipts.csv --html var/my-review.html
~~~

**Try a missing fee.** Copy the example receipts CSV. Clear the `0.50` in the `tax` column on line 3, keeping both commas. Point `--receipts` in the first command to the copy and rerun it. The report flags missing stamp duty on line 3 and excludes this trade from verified net P&L. [See reconciliation tests](../tests/test_review_validation.py)

Duplicate field aliases must agree. For example, `filled_qty` of 100 and `成交数量` of 500 stop the import with a source line number. Quantities of 100 and 100.0 count as equal.

You can import fills alone. If you include order snapshots for a signal and date, supply `order_id`, `order_qty`, `filled_qty` and `status`. One order on a given day can belong to only one signal. Conflicting sides, quantities, or order statuses require review. A partial fill followed by cancellation of the remainder is checked against the executed quantity.

Open `var/trade-review.html`. Verified net P&L includes only closed trades with verified fills and fees. The report shows receipt line numbers where available (`review_lines` in JSON) and the SHA-256 hashes of both inputs.

**Invisible characters in IDs.** If you see `record 4: trade_id contains invisible characters`, check line 4 against the broker export. Pasting can introduce zero-width characters. Restore the original identifier, preserving leading zeros, and rerun. Signal and order IDs are checked too.

**Check inconsistent exports.** A duplicated JSON key, ambiguous CSV headers or a malformed daily row stops processing. For reconciliation, review conflicting statuses, quantities and timestamps against the original export. After correcting the inputs, run the command again. A failed import leaves the last successful HTML report in place.

### Connect reconciliation to your system

Keep generating signals in your existing strategy system. Start with one account, map your signals and broker export to the two CSV formats above, and link records by `signal_id`. Try an anonymized sample first and check each trade against the original statement.

- **Dashboards and scheduled jobs** can run the `review` command above without `--html var/trade-review.html` to read JSON from standard output. If the command fails, keep the last successful report while you investigate the input.
- **Python projects** can call [`build_report`](../trade_review/review.py) directly. Reconciliation alone uses only the Python standard library. Run this example from the project root.

~~~python
from pathlib import Path
from trade_review.review import build_report

report = build_report(Path("examples/signals.csv"), Path("examples/receipts.csv"))
for row in report["signals"]:
    print(row["signal_id"], row["sample_status"], row["realized_net_pnl"])
~~~

The example returns `CLOSED_VERIFIED` and `27.50` for `demo-closed`. Include that amount in verified net P&L. For `demo-waiting`, the result is `WAITING_FOR_RECEIPT` and `None`. Label the missing receipt and leave P&L blank. A zero would suggest that the trade broke even.

Python returns net P&L as a `Decimal` or `None`. The CLI encodes the same field as a decimal string or `null` in JSON. Sum only records marked `CLOSED_VERIFIED`.

Local reconciliation reads files. It does not sync brokerage accounts or place orders. You can [configure market data and notifications](#market-data-and-notifications) separately.

### Pilot checklist

Use a batch that operations has already reconciled. Keep the source statements and manual decisions. Run `review` on the same batch and compare results signal by signal. Include the original buys for trades spanning multiple days.

| Test case | Expected result |
| --- | --- |
| A cancelled buy order explicitly shows zero shares filled | The report confirms no fill. If the signal has no receipt at all, it is flagged for review instead. |
| One order fills in two lots of 60 and 40 shares, with an exact duplicate of the second fill | The total stays at 100 shares and `duplicate_receipts` is 1. A conflicting quantity under the same trade ID on the same day stops the import for investigation. |
| Buy 100 shares, sell only 40 and provide all fees | The report shows 60 shares remaining and leaves net P&L blank for that signal. |
| The sell receipt for a closed trade lacks stamp duty | The report flags the missing fee and shows the source line. Enter the amount from the statement, rerun and reconcile the net result. |
| A receipt has a blank signal ID | `unlinked_receipts` counts the row separately. Supply the ID and rerun to include the execution. |

**Dashboard checks.** Sum net P&L only for `CLOSED_VERIFIED` trades. Show “—” when none qualify. Count each signal with missing receipts, missing fees or conflicting records once. The tool uses the fees supplied in the export. Your team still verifies the fee schedule and source statements.

**Assess the business case.** Compare staff minutes, missed exceptions and false alarms on the same batch. Include file preparation, signal mapping, investigation and reruns. Record the file hashes in `inputs` so you can identify the data behind each run.

## Full demo

To follow the video, install the dependencies once. The demo then runs locally with synthetic data and no external services. The two supplemental examples are independent of the trade review.

~~~sh
python -m pip install -r requirements.txt
python -m ashare_assistant demo --html var/demo-review.html
~~~

Open `var/demo-review.html` in a browser. The report is in Chinese. Look for the verified net P&L at the top, then check each row under 成交对账 (execution review). Run `python -m ashare_assistant demo` for JSON output.

- The **market snapshot** scores 0.85 under the rules. A 60% success probability and a 6% loss on failure give a medium risk rating.
- The **signal replay** uses the January 5 close as its baseline. The first, third, and fifth subsequent closes are 2%, 4%, and 6% higher. These price changes do not enter the trade's net P&L.

Use `python3` where required. If your system blocks global installation, run `python -m venv .venv` first. Use `.\.venv\Scripts\python.exe` on Windows or `.venv/bin/python` on macOS or Linux in place of `python` for installation and subsequent commands.

### Read a market and risk snapshot

Follow the [market snapshot JSON](../examples/market_snapshot.json) format and replace the path after `--input`.

~~~sh
python -m ashare_assistant market --input examples/market_snapshot.json
~~~

Provide `market.index_sh.change_pct`, non-negative `market.volatility` and all four counts in `market.market_breadth`. Missing or inconsistent required values stop the command before it emits weights. The `breadth_count` field totals advancing and declining stocks. The `confidence` field is a rule score (`rule_score`), with no win-rate calibration.

Each strategy has its own coefficient. Multiply its base weight by the market and strategy fit factors, then by `0.7 + 0.3 × rule score`. Clamp to 0.1–1.5 and round to two decimal places. In a downtrend, lowering the score from 1 to 0 reduces the moving-average strategy weight from 0.20 to 0.14. The weights need not sum to one.

Supply `risk.probability` as the assumed success probability and `risk.severity` as the loss fraction if the trade fails. Both are numbers from 0 to 1 inclusive. The JSON result echoes these assumptions as `success_probability` and `loss_fraction_if_failed`.

### Replay a signal

Enter the signal date and its closing price, then supply [daily prices](../examples/historical_prices.csv) for the period that follows.

~~~sh
python -m ashare_assistant outcome --date 2026-01-05 --close 10 --prices examples/historical_prices.csv
~~~

Provide daily prices for one stock. Keep all six digits if supplying `code` or `ts_code`. Prices must be positive and finite, with open and close inside the low-to-high range. Turnover must be finite and non-negative. Invalid values and duplicate dates stop the calculation.

**Why does the example show three different changes?** The signal close was 10 yuan. The next observed session opened at 10.10 and closed at 10.20.

| Measurement | Example |
| --- | --- |
| Signal close to next close, `return_close_close_1d` | 2.00%, including the opening gap |
| Next open to that day's close, `return_open_close_1d` | About 0.99% |
| Open to close after estimated costs, `net_return` | About 0.81% after deducting 0.08 and 0.10 percentage points for fees and slippage |

These research figures measure price changes. They do not establish realized profit. The example leaves `net_return` unset for zero first-bar turnover or an absolute opening gap of at least 9.5% relative to the previous close. The threshold is a research assumption.

The [shadow report](../core/shadow_research.py) counts each stock once per signal date in each group. Tags for the same stock and signal date share a price query within a batch. Conflicting observation dates, prices, costs or opening eligibility flags exclude the stock for that day. The report recalculates from stored opens, closes and costs without rewriting historical records. Direct readers of older ledgers should recompute on the same basis before comparing batches.

By default, `observation_dates` lists the bars used. The status is `pending` for no subsequent rows, `partial` for one to four and `complete` for five. Row counts alone cannot rule out missing sessions, so `calendar_verified` defaults to `false`.

Optionally supply an independent [calendar CSV](../examples/trading_dates.csv) with a `trade_date` column covering the signal and at least the next five trading sessions. The tool compares each available date to your calendar and reports the first mismatch. The check relies on the accuracy of that calendar.

~~~sh
python -m ashare_assistant outcome --date 2026-01-05 --close 10 --prices examples/historical_prices.csv --calendar examples/trading_dates.csv
~~~

## Architecture

**Screening path**　Connect your universe and data feeds to the [watchlist rules](../core/stock_picker.py) or [four-check scanner](../core/channel_b_scanner.py) and pass candidates to your research dashboard. The diagram below covers the separate analysis and review commands. Keep your own mapping between candidates, signals and receipts for execution review.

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

The [CLI](../ashare_assistant/__main__.py) selects the module for each subcommand. `demo` runs all three paths against sample data and demonstrates a turnover cross-check. `demo` and `review` can also export a [local HTML report](../ashare_assistant/report.py).

| Module | Responsibilities and implementation |
| --- | --- |
| Market and risk | [Regime detection](../core/market_state.py) drives [strategy weight adjustments](../core/strategy_adjuster.py). [Risk assessment](../core/risk_manager.py) uses the supplied success probability and loss fraction on failure. |
| Historical replay | The [outcome calculator](../core/outcome_backfill.py) uses subsequent prices to calculate holding-window performance and estimate slippage and fees. |
| Execution reconciliation | The [review report](../trade_review/review.py) links records by `signal_id`, counts duplicate and unmatched receipts, and records the SHA-256 hashes of both inputs. |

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
- **Schedules.** Run `python -m ashare_assistant tasks` to list the original task schedule. Executing the scheduled services requires their corresponding data, storage, and notification settings. See the [environment variable examples](../.env.example).

In the `dispatch` result, `sent` counts confirmed bot receipts, `unconfirmed` counts new uncertain deliveries and `awaiting_review` counts all outstanding ones. After an empty response or timeout, check the chat before using `resolve` to archive or requeue a message. See the [notification guide](NOTIFICATIONS.md) for both commands. The review policy can also suppress market reports.

### Extension modules

| Existing module | Role and runtime dependencies |
| --- | --- |
| [Level-2 services](../services/level2/) | Parse real-time quotes. Storage and queries require a configured data source. |
| [Database access](../core/db/) · [SQL](../sql/) | Provide data access and schemas for the signal ledger and receipt reconciliation. Set up PostgreSQL before enabling them. |
| [youzi research](../youzi/) | Covers sentiment cycles, market events, strategy research, and paper records. Some research depends on Tushare or ClickHouse. |
| [Workflows](../workflow/) · [Schedule configuration](../scheduled_push/config.py) | Define pre-market, intraday, and post-market tasks. Running those tasks requires the relevant data and notification services. |

See the [extension guide](EXTENSIONS.md) for the four analysis modules, local strategy table and optional news models. The legacy multi-factor backtest and multi-source news collector require adapters outside this distribution. See [Verification](#verification) for deployment status.

## Verification

### Historical research and evidence

The author reports testing early rules against the market in February and March. The following sources document the scope and methods of the public research code.

- The [historical simulation of the earlier screen](../services/zb_six_month_account_backtest.py) targets February 2 through July 31, 2026. It models next-open fills after a closing signal and includes commissions, stamp duty and slippage in monthly account results. Reproduction requires external quotes, archived scores and trade features. The fixed universe introduces survivorship bias. The historical screen required prices within 5% of the 20-day moving average. The current screen also has an extended range, so results need separate evaluation.
- [Timing tests](../tests/test_account_replay_timing.py) vary the daily low, high or close to check that later exits cannot supply cash or slots for opening purchases. Regenerate any simulations made before this correction. These tests use fictional prices to check behavior.
- [Accumulation research](../services/hidden_accum_shadow.py) tracks price behavior after a pattern. A stock can beat the index while losing value. This measure does not establish a monthly account return.

The repository lacks the full signals, broker records and account equity history required to verify live returns for February or March. The project makes no monthly return guarantee. Freeze each rule version and universe before a pilot. Track selections, exclusions, missing data, analyst time, benchmark results and drawdowns by month. Report simulated and actual outcomes separately, including losing months and all out-of-sample periods.

### Engineering checks

**Local checks** · Run the standard-library demo before installing dependencies with `python -S -m ashare_assistant demo --review-only`. The test suite covers missing fees, split fills, conflicting times and statuses, repeated inputs, and notification retries.

**Cross-platform checks** · [View GitHub Actions runs on main](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml?query=branch%3Amain). Each push schedules Python 3.11 and 3.14 tests on Windows, macOS, and Ubuntu.

| Area | Status |
| --- | --- |
| Stock screening | Synthetic scores, flows and quotes verify both initial lists and custom rules. These tests cannot verify live returns. |
| Intraday spikes | [Offline tests](../tests/test_intraday_rise_example.py) vary price speed, large-trade direction and the moving average. They also check rejection of an explicit short window. Live alert performance remains unverified. |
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
| [ashare_assistant](../ashare_assistant/) | Command-line entry point, demo, and data adapters |
| [core](../core/) | Market data, regime detection, strategy weights, risk, replay, and queuing |
| [trade_review](../trade_review/) | Signal and execution reconciliation, fees, and P&L |
| [youzi](../youzi/) | Market sentiment, event scanning, paper records, and strategy research |
| [services](../services/) · [sql](../sql/) | Market services, briefings, execution records, and database schemas |
| [workflow](../workflow/) · [scheduled_push](../scheduled_push/) | Workflows and schedules |

The [historical architecture notes](ARCHITECTURE.md) describe the original deployment. Use this guide for setup and configuration of the public version.
