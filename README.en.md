<h1 align="center">A-Share Trading Assistant</h1>

<p align="center"><strong>Open-source post-trade reconciliation for quant research and trading operations teams in China’s A-share market</strong></p>

<p align="center">
  <a href="#run-a-pilot">Run a pilot</a> ·
  <a href="#quick-start">Try it offline</a> ·
  <a href="docs/guide.md#use-your-own-data">Import CSV files</a> ·
  <a href="README.md">简体中文</a>
</p>

A-Share Trading Assistant checks broker orders, fills and fees by signal ID in your existing research workflow. **Operations can focus on exceptions instead of comparing spreadsheets line by line. Researchers can review strategies using net P&L from actual fills.**

For example, a buy signal appears in the strategy log but there is no matching fill. A cancellation receipt confirming zero fills lets operations close the case. A missing receipt still needs investigation.

| Team | What the team can do after the close |
| --- | --- |
| Trading operations | Find missing receipts, incomplete fees and conflicting quantities. Trace flagged receipt rows back to the original export by line number. |
| Quant research | Separate open positions from closed trades with verified fills and fees. Use the strategy version in the output to group results in your own dashboard. |
| Platform engineering | Feed results to existing dashboards or scheduled jobs. Store signal IDs and input file hashes alongside reports to identify the exact files behind each run. |

## Run a pilot

1. **Start with one account.** Map anonymized records from one broker and account to the [signal ledger](examples/signals.csv) and [broker receipts](examples/receipts.csv). Your team supplies the `signal_id` that links each execution to a signal.
2. **Check the results against your current process.** Review the local HTML report against broker statements, including split fills, duplicate receipts and missing fees. Compare staff time, missed exceptions and false alarms.
3. **Connect your workflow.** Once you can explain the results, [call the Python function or read CLI JSON](docs/guide.md#connect-reconciliation-to-your-system) to display verified trades and exceptions separately.

Local reconciliation reads exported files, requires no broker login and places no orders. Net P&L covers only verified closed trades in the supplied signals. Account equity and unrealized P&L need separate calculations.

[Pilot checklist](docs/guide.md#pilot-checklist) · [Architecture](docs/guide.md#architecture) · [Verified capabilities and limitations](docs/guide.md#verification)

## A sample report

In this fictional example, one trade earned **CNY 27.50** after fees. The other signal has no receipt. Its net P&L stays blank until operations investigates.

![Local report showing one verified trade and one signal awaiting a receipt](docs/images/review-demo.png)

## Quick start

Use **Python 3.11 or later**. The offline reconciliation demo needs only the standard library.

**On Windows**, [download the source ZIP](https://codeload.github.com/tongxuanrui/ashare-trading-assistant/zip/refs/heads/main), extract it and double-click `start-demo.cmd` to open the report in your browser.

**From a terminal**, run these commands. If you already have the source, run only the last line from the project root. Use `python3` if needed on macOS or Linux.

~~~sh
git clone https://github.com/tongxuanrui/ashare-trading-assistant.git
cd ashare-trading-assistant
python -m ashare_assistant demo --review-only --html var/sample-review.html
~~~

Open `var/sample-review.html`. The report is in Chinese. Click **查看首条待核对信号** to jump to the first unresolved signal. Expand **换成自己的 CSV 文件** for the import command.

[Import your data](docs/guide.md#check-fills-and-fees) · [Review historical signals](docs/guide.md#replay-a-signal) · [Connect Tushare and Feishu](docs/guide.md#market-data-and-notifications)

**Video · 1 min 26 s · Mandarin**　Check fees and import your own CSV files. The video uses the [full demo](docs/guide.md#full-demo), which requires additional dependencies.

https://github.com/user-attachments/assets/c40d8de7-c32f-4c10-bc02-45c19273dd41

[Automated tests](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml) · [MIT license](LICENSE) · [Report issues](https://github.com/tongxuanrui/ashare-trading-assistant/issues) with fictional data only. Remove account identifiers, credentials and transaction details.
