# 历史扩展的可用范围

日常复盘请从 [README](../README.md) 的 `python -m ashare_assistant` 命令开始。使用这些命令无需配置下列扩展。本文只记录在公开源码上可以复现的离线检查。

| 模块 | 可复现的操作 | 使用限制 |
| --- | --- | --- |
| `agents.daily_strategy_review` | 读取本地策略表，在内存数据库中生成报告片段 | 完整复盘还需要历史交易和策略统计表。代码里的改进幅度是模拟值。 |
| `agents.abnormal_move_investigator`、`agents.intelligence_engine` | 导入模块，按证券代码读取本地配置 | 原实时扫描使用的 `core.tushare_client.get_client` 未提供。仅配置行情令牌无法启用。 |
| `agents.news_driven_analyzer` | 导入模块 | 分析依赖历史新闻、持仓和观察列表，未验证真实数据及推送。 |
| `scripts.backtest_runner` | 查看旧参数帮助 | 缺少原行情模块 `utils.data_fetcher` 和评分模块 `stock_scorer`。公开版无法复现旧多因子回测，原报告另依赖 `tabulate`。 |
| `services.news` | 校验单条新闻数据，在内存中写入和查询 | 需要下方可选依赖。内存数据随进程退出而消失。 |
| `services.news.simple_service` | 安装新闻扩展后导入旧接口 | 缺少原多源采集器 `services.news.crawlers`，无法启动。离线模型测试没有验证任何外部新闻源。 |

如需查看某条历史信号后续的价格变化，可运行 `python -m ashare_assistant outcome --help`。这个命令读取本地日线，不生成股票池、评分或组合回测结果。

## 检查历史模块和策略表

在仓库根目录使用已安装 [基础依赖](../requirements.txt) 和 pytest 的环境运行。

```sh
python -m pytest -q tests/test_historical_extensions.py
python -m scripts.backtest_runner --help
```

[策略表示例](../examples/stock_strategies.example.json) 只有占位符。手动指定文件即可验证格式。

```sh
python -c "from agents.stock_strategy_table import load_strategy_table; print(len(load_strategy_table('examples/stock_strategies.example.json')))"
```

预期输出为 `1`。自用时将副本保存在已被 Git 忽略的 `var/` 下，用实际证券代码替换 `EXAMPLE`，并填写自己的数据。代码要与历史数据库中的标识完全一致。将环境变量 `ASHARE_STOCK_STRATEGIES` 指向该副本的路径。未设置时，策略表为空，查询不存在的代码会明确报错。

- `name`、`sector` 分别为名称和行业，均必填。
- `stop_loss`、`take_profit` 按百分数显示，`position_ratio` 为 0 到 1 的比例。示例中的零仅用于演示格式。
- `concept_keywords` 可填关键词数组，`notes` 可填备注。

## 单独验证新闻模型

如只需校验新闻对象和测试内存存储，可以在独立的 Python 环境中运行以下命令。无需配置行情令牌、数据库或通知账号。

```sh
python -m pip install -r requirements-news.txt pytest
python -m pytest -q tests/test_news_extension.py
```

预期三个用例通过，分别检查缺少依赖时的提示、新闻字段校验和内存读写、旧采集器缺失时的报错。仅安装基础依赖且缺少 Pydantic 2 时，后两个用例会跳过。
