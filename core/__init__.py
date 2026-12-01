"""OpenClaw 核心基础设施层"""

# ---------------------------------------------------------------------------
# 出站代理免疫（2026-10-27）
# 本机 Windows 注册表启用了系统代理 127.0.0.1:7892，但该代理常不在运行。
# Python 的 urllib / requests 会自动读取注册表代理，导致所有出站 HTTPS 报
# WinError 10061（连接被拒）。2026-10-27 持仓告警因此整整一天没能送达。
# 我们依赖的出口（tushare / 飞书 / 腾讯行情 / ClickHouse / NATS）直连均正常，
# 因此这里统一默认绕过代理；需要代理的调用可自行覆盖 NO_PROXY。
# ---------------------------------------------------------------------------
import os as _os

_os.environ.setdefault("NO_PROXY", "*")
_os.environ.setdefault("no_proxy", "*")

from core.config import get_config, get_watchlist, get_holdings, get_tushare_token
from core.tushare_client import get_pro, ts_call
from core.indicators import calc_ma, calc_ema, calc_rsi, calc_macd, calc_kdj, calc_atr, calc_bollinger
from core.database import ensure_db, get_conn
