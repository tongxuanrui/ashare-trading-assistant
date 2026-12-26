<h1 align="center">A-Share Trading Assistant</h1>

<p align="center"><strong>Match strategy signals to broker fills and see what each closed trade earned or lost after fees.</strong></p>

<p align="center">
  <a href="#quick-start">Try it offline</a> ·
  <a href="docs/guide.md#use-your-own-data">Import CSV files</a> ·
  <a href="docs/guide.md#connect-reconciliation-to-your-system">Connect a dashboard</a> ·
  <a href="README.md">简体中文</a>
</p>

**A-Share Trading Assistant** is an open-source trade review tool for China's A-share market. Compare your strategy signals with broker exports to see which trades closed, which signals lack execution records and where fees are missing.

Open a local HTML report or feed the results to your research dashboard using your existing strategies and data sources. **Local reconciliation requires no broker login and places no orders.**

## Two signals, one verified trade

The fictional [signals](examples/signals.csv) and [broker receipts](examples/receipts.csv) contain two signals. Only one has the fills and fees needed to verify the outcome.

- **First signal.** Buy 100 shares at CNY 10.00 and sell all 100 the next day at CNY 10.30. The gross profit is CNY 30.00. Fees of CNY 2.50 leave **CNY 27.50 net**.
- **Second signal.** No matching receipt exists. The report flags the missing record, displays “—” for net P&L and excludes it from the total.

![The local report shows CNY 27.50 in verified net profit and one signal awaiting receipts](docs/images/review-demo.png)

## Quick start

Use **Python 3.11 or later**. This reconciliation example needs only the standard library and runs offline after download.

**On Windows**, [download the source ZIP](https://codeload.github.com/tongxuanrui/ashare-trading-assistant/zip/refs/heads/main), extract it and double-click `start-demo.cmd`. The report opens in your default browser.

**From a terminal**, run the following commands. If you already have the source, run only the last line in the directory containing `ashare_assistant` and `examples`. Use `python3` if needed on macOS or Linux.

~~~sh
git clone https://github.com/tongxuanrui/ashare-trading-assistant.git
cd ashare-trading-assistant
python -m ashare_assistant demo --review-only --html var/sample-review.html
~~~

Open `var/sample-review.html`. The report is in Chinese. Click **查看首条待核对信号** to jump to the first unresolved signal. Expand **换成自己的 CSV 文件** for the import command.

## Use your own data

1. Prepare both files for one account and link each fill to its signal using `signal_id`. Enter `0` for a known zero fee and leave unknown amounts blank.
2. Replace both input paths below and open `var/trade-review.html`. Check missing fees and conflicting quantities against the broker statement.

~~~sh
python -m ashare_assistant review --signals examples/signals.csv --receipts examples/receipts.csv --html var/trade-review.html
~~~

[CSV formats and error examples](docs/guide.md#check-fills-and-fees) · [Install the full demo](docs/guide.md#full-demo)

**Video · 1 min 26 s · Mandarin**　Check fees and import your own CSV files. The video uses the full demo, which requires extra dependencies for market analysis and historical replay.

https://github.com/user-attachments/assets/c40d8de7-c32f-4c10-bc02-45c19273dd41

## Connect your research tools

| Goal | Integration |
| --- | --- |
| Add reconciliation to a dashboard | [Read JSON or call the Python function](docs/guide.md#connect-reconciliation-to-your-system). Sum net P&L only for `CLOSED_VERIFIED` records. |
| Review historical signals | [Load daily prices and a trading calendar](docs/guide.md#replay-a-signal). Price changes are tracked separately from trading P&L. |
| Connect data and messaging | [Set up Tushare, Feishu or Lark](docs/guide.md#market-data-and-notifications) with your own accounts and configuration. |

[Architecture](docs/guide.md#architecture) · [Verification scope](docs/guide.md#verification) · [Automated tests](https://github.com/tongxuanrui/ashare-trading-assistant/actions/workflows/compatibility.yml) · [MIT license](LICENSE)

Use fictional data when [reporting issues](https://github.com/tongxuanrui/ashare-trading-assistant/issues). Remove credentials, account identifiers and actual transaction details.
