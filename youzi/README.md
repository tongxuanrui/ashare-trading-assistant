# youzi —— 游资战法子系统

> 把上一轮讨论的"游资认知框架改造"落地成代码。
> **定位**：不追求"成为游资"（资金+速度散户拿不到），追求"偷游资的脑子"——
> 情绪周期 / 龙头卡位 / 接力博弈 / 龙虎榜 / 纪律红线，做一个比 99% 散户跟随者更冷静的纪律型猎物。

## 三条铁律
1. **不碰 core\**：只单向 `import core` 读数据/工具，绝不改 core 一行。
2. **不写主库**：自己的 `youzi.db`，主库 `openclaw.db` 只读。
3. **影子模式默认开**（`YOUZI_SHADOW=true`）：只记录"会怎么做"，验证够样本前**绝不实盘、绝不推交易信号**。

## 架构（快慢双环）
```
快环(秒级,纯规则,不调LLM)          慢环(盘后,LLM)
  emotion/cycle_dashboard ①情绪温度计     research/next_relay ⑥接力预判
  scanner/anomaly        ②全市场异动          model/relay_premium 溢价统计
  scanner/leader         ③龙头卡位
  discipline/guard       ④纪律红线        输出
  data/limit_up_repo                       shadow/paper_log   影子日志
  data/lhb_repo          ⑤龙虎榜席位        shadow/daily_report 盘后复盘
  data/sources           数据源适配(tushare/降级)
```

## 快速开始（在 `.` 下）
```bat
python -m youzi.run init                  REM 建 youzi.db（默认 ./data/youzi.db）
python -m youzi.run dashboard 2026-06-10   REM 看某日情绪温度（需 .env 配 TUSHARE_TOKEN）
python -m youzi.run fast 2026-06-10        REM 快环：情绪→龙头→纪律→影子记录
python -m youzi.run backfill 2026-06-10     REM 次日回填（隔天跑）
python -m youzi.run report 2026-06-10       REM 盘后游资视角复盘
python -m youzi.run stats                   REM 影子战绩
```

## 数据依赖
- **情绪温度计/龙头/龙虎榜** 需全市场涨停数据 → tushare（`.env` 填 `TUSHARE_TOKEN`）。
  未配置 token 时自动降级为空源，**骨架不崩**，但算不出真实数字。
- **盘中异动扫描**（scanner/anomaly）需实时全市场涨速 → Phase1 待接（rt_k 轮询/问财）。
- **接力预判**（research/next_relay）需 LLM → Phase2 接 core 的 K2.6 客户端（集成点已标 TODO）。

## 配置（`youzi/config.py` 或环境变量）
| 变量 | 默认 | 说明 |
|---|---|---|
| `YOUZI_DB_PATH` | ./data/youzi.db | 本子系统库 |
| `OPENCLAW_DB_PATH` | ./data/openclaw.db | 主库(只读) |
| `TUSHARE_TOKEN` | (空) | 全市场数据 |
| `YOUZI_SHADOW` | true | 影子模式(绝不实盘) |
| `YOUZI_PUSH` | false | 影子期不推送 |

## 阶段路线（每阶段一道验证门）
- [x] **Phase 0 骨架**：包结构 + youzi.db + 情绪温度计/龙头/纪律/溢价 真逻辑
- [x] **Phase 1+ 微观结构实验室**（2026-06-11，见 `PHASE1_DESIGN.md`）：
  - `history/` 情绪周期+涨停史回填 2025-05~今（tushare 代理，~254 交易日）
  - `micro/auction.py` 竞价博弈解码（9:20 前后虚拟价轨迹→诱多检测，全市场逐日）
  - `micro/board_micro.py` 封板显微镜（扫板速度/封单衰减/尾盘回封，ClickHouse 3秒快照）
  - `tactics/` 三战法（竞价弱转强/首板次日接力/龙头二板）+ `backtest/` T+1 诚实回测器
  - 入口 `python -m youzi.lab`（backfill/auction/board/backtest/calib/study/full）
- [ ] **Phase 2 模型**：龙虎榜席位指纹 + LLM 接力预判接入
- [ ] **Phase 3 影子≥1月**：全链路只记不做，统计胜率/退潮空仓有效性
- [ ] **Phase 4 灰度**：纪律红线接真实推送，先只告警不下单

## 接入运行时（Phase4，不改 core）
两选一：① 新增独立 Windows 计划任务跑 `python -m youzi.run report`（盘后）；
② 在 `HEARTBEAT.md`（**改前备份**）加一行调用。绝不动 core。

> ⚠️ 情绪周期判断是命门：判断对了纪律放大盈利，错了放大亏损。
> **影子模式跑够样本、统计可信之前，绝不接实盘。** 这是对真金白银唯一负责任的做法。
