"""
统一配置中心 — 所有系统配置集中管理
任何新增/修改配置只需改这里，不需要到处找
"""
import sqlite3, json, os
from typing import Any, Optional

DB = './data/openclaw.db'

# ═══════════════════════════════════════════
# 1. 核心路径
# ═══════════════════════════════════════════
import os
WORKSPACE = '.'
DATABASE = os.getenv('OPENCLAW_DB_PATH', './data/openclaw.db')
WEBHOOK = os.getenv('FEISHU_WEBHOOK')  # 空值表示使用Supervisor管理的目标出口

# ═══════════════════════════════════════════
# 2. 数据源
# ═══════════════════════════════════════════
DATA_SOURCES = {
    'tushare':   {'token_env': 'TUSHARE_TOKEN', 'usage': '行情/基本面/分钟线'},
    'mqtt':      {'host': 'lv2.base32.cn', 'port': 1883, 'usage': 'L2实时逐笔数据'},
    'clickhouse': {'host': 'localhost', 'port': 8123, 'db': 'share', 'usage': 'L2历史汇总'},
    'news_api':  {'url': 'https://realtime-news.top/api/quant/news', 'usage': '实时新闻'},
    'bailian':   {'api_env': 'DASHSCOPE_API_KEY', 'usage': '百炼联网搜索'},
    'paddleocr': {'url': 'https://xfy1tevcgexazdj1.aistudio-app.com/ocr', 'usage': '截图OCR识别'},
    'deepseek':  {'api_env': 'DEEPSEEK_API_KEY', 'usage': '主模型/数据层'},
    'kimi_k26':  {'api_env': 'MOONSHOT_API_KEY', 'usage': '分析引擎/K2.6'},
}

# ═══════════════════════════════════════════
# 3. 监控股票池
# ═══════════════════════════════════════════
STOCK_POOL = {
    'monitor': {
        '000762': '西藏矿业', '002085': '万丰奥威', '002261': '拓维信息',
        '002272': '川润股份', '002896': '中大力德', '002906': '华阳集团',
        '300170': '汉得信息', '600010': '包钢股份', '600118': '中国卫星',
        '600206': '有研新材', '600536': '中国软件', '600595': '中孚实业',
        '601899': '紫金矿业', '603019': '中科曙光',
    },
    'main': {
        '000938': '紫光股份', '002709': '天赐材料',
        '300339': '润和软件', '600487': '亨通光电',
    },
}

def get_all_codes() -> list:
    """获取所有监控代码"""
    all_codes = list(STOCK_POOL['monitor'].keys()) + list(STOCK_POOL['main'].keys())
    return sorted(set(all_codes))

# ═══════════════════════════════════════════
# 4. 板块映射（新增/修改在这里）
# ═══════════════════════════════════════════
SECTOR_MAPPING = {
    '000762': '新能源车', '002085': '低空经济', '002261': 'AI算力',
    '002272': 'AI算力', '002896': '机器人', '002906': '自动驾驶',
    '300170': 'AI算力', '600010': '稀土永磁', '600118': '商业航天',
    '600206': '固态电池', '600536': '信创软件', '600595': '有色金属',
    '601899': '有色金属', '603019': 'AI算力', '000938': 'AI算力',
    '002709': '固态电池', '300339': 'AI算力', '600487': '通信5G',
}

# ═══════════════════════════════════════════
# 5. 策略参数
# ═══════════════════════════════════════════
STRATEGY = {
    'stop_loss_default': 0.05,      # 默认止损5%
    'position_max_single': 0.30,    # 单票最大30%
    'position_max_total': 0.80,     # 总仓位最大80%
    'trading_style': '超短做T',      # 交易风格
    'hold_days_max': 3,             # 最大持有天数
    'breakout_score_threshold': 6,   # 突破扫描器阈值
    'price_alert_threshold': 3.0,   # 价格告警阈值(%)
    
    # 五维评分权重
    'five_dim_weights': {
        'technical': 0.30,  # 技术形态
        'fund': 0.25,        # 资金流向
        'sector': 0.20,      # 板块热度
        'market': 0.15,      # 大盘配合
        'sentiment': 0.10,   # 基本面
    },
}

# ═══════════════════════════════════════════
# 6. 心跳调度
# ═══════════════════════════════════════════
HEARTBEAT_SCHEDULE = {
    'active_hours': '08:55-15:30',
    'interval': 15,              # 分钟
    'lunch_silence': '11:30-13:00',
    'tasks': {
        'stop_loss':       {'interval': 15,  'trading_only': True},
        'price_alert':     {'interval': 15,  'trading_only': True},
        'multi_risk':      {'interval': 60,  'trading_only': True},
        'breakout_scanner': {'interval': 60, 'trading_only': True},
        'nudge':           {'interval': 1440, 'trading_only': False, 'time': '09:00'},
        'evolution':       {'interval': 1440, 'trading_only': False, 'time': '15:05'},
        'premarket':       {'interval': 1440, 'trading_only': True,  'time': '08:55'},
        'healthcheck':     {'on_startup': True},
    },
}

# ═══════════════════════════════════════════
# 7. 模型配置
# ═══════════════════════════════════════════
MODELS = {
    'primary': 'deepseek/deepseek-v4-pro',    # 主会话/数据层
    'analyst': 'moonshot/kimi-k2.6',          # 分析引擎
    'thinking': 'high',
    'timeout_short': 60,   # 秒
    'timeout_long': 120,   # 秒
}

# ═══════════════════════════════════════════
# 8. 数据归档
# ═══════════════════════════════════════════
ARCHIVE = {
    'l2_order_hot_days': 7,    # 热数据保留天数
    'vacuum_interval': 7,      # VACUUM间隔(天)
    'max_db_size_gb': 25,      # 告警阈值
}

# ═══════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════

def get_config(key: str, default: Any = None) -> Any:
    """从PostgreSQL system_config读取动态配置"""
    from core.business_config import get_raw
    return get_raw(key, default)

def set_config(key: str, value: str):
    """写入PostgreSQL配置"""
    from core.business_config import set as set_business_config
    set_business_config(key, value)

def dump_all_configs() -> dict:
    """导出全部配置"""
    return {
        'paths': {'workspace': WORKSPACE, 'database': DATABASE},
        'data_sources': list(DATA_SOURCES.keys()),
        'stock_pool': {k: len(v) for k, v in STOCK_POOL.items()},
        'total_stocks': len(get_all_codes()),
        'sectors': len(set(SECTOR_MAPPING.values())),
        'strategy': STRATEGY,
        'heartbeat': HEARTBEAT_SCHEDULE,
        'models': MODELS,
        'archive': ARCHIVE,
    }

if __name__ == '__main__':
    import json as j
    print(j.dumps(dump_all_configs(), ensure_ascii=False, indent=2))
