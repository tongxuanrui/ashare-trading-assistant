import sys


"""
统一配置管理 — 合并所有碎片化配置为单一来源

优先级: 环境变量 > config.yaml > 默认值
"""

import os
import json
from pathlib import Path
from functools import lru_cache

WORKSPACE = Path(__file__).parent.parent.resolve()
CONFIG_FILE = WORKSPACE / 'config.yaml'
LEGACY_CONFIG = WORKSPACE / 'scripts' / 'config.json'

# ============ 默认配置 ============
DEFAULTS = {
    # Tushare
    'tushare_token': '',

    # 飞书
    'feishu_webhook': '',

    # 选股参数
    'top_picks_count': 3,
    'candidate_pool_size': 30,
    'min_total_score': 60,
    'history_lookback_days': 120,
    'new_stock_days_threshold': 60,
    'api_sleep': 0.3,

    # 市场自适应
    'market_temp_enabled': True,
    'data_freshness_auto_update': True,
    'holdings_diagnosis_enabled': True,

    # 回测
    'backtest_hold_days': 3,
    'backtest_lookback_days': 30,
    'backtest_enabled': False,  # 回测功能开关，默认关闭

    # 排除规则
    'exclude_patterns': ['ST', '*ST'],
    'exclude_prefixes': ['688', '8'],
}


def _load_yaml_config():
    """加载 YAML 配置（如果 PyYAML 可用）"""
    if not CONFIG_FILE.exists():
        return {}
    try:
        import yaml
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f) or {}
    except ImportError:
        # 没有 PyYAML，尝试简单解析
        return {}


def _load_legacy_config():
    """兼容旧的 scripts/config.json"""
    if not LEGACY_CONFIG.exists():
        return {}
    try:
        with open(LEGACY_CONFIG, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


@lru_cache(maxsize=1)
def get_config():
    """获取合并后的配置字典"""
    config = dict(DEFAULTS)

    # Layer 1: legacy config.json
    legacy = _load_legacy_config()
    if legacy.get('tushare_token'):
        config['tushare_token'] = legacy['tushare_token']
    if legacy.get('watchlist'):
        config['watchlist'] = legacy['watchlist']
    if legacy.get('weights'):
        config['scorer_weights'] = legacy['weights']

    # Layer 2: config.yaml (higher priority)
    yaml_cfg = _load_yaml_config()
    config.update({k: v for k, v in yaml_cfg.items() if v is not None})

    # Layer 3: environment variables (highest priority)
    env_map = {
        'TUSHARE_TOKEN': 'tushare_token',
        'FEISHU_WEBHOOK': 'feishu_webhook',
        'TOP_PICKS_COUNT': ('top_picks_count', int),
        'CANDIDATE_POOL_SIZE': ('candidate_pool_size', int),
        'MIN_TOTAL_SCORE': ('min_total_score', int),
    }
    for env_key, cfg_key in env_map.items():
        val = os.environ.get(env_key)
        if val:
            if isinstance(cfg_key, tuple):
                config[cfg_key[0]] = cfg_key[1](val)
            else:
                config[cfg_key] = val

    return config


def get_tushare_token():
    """获取 Tushare token"""
    return get_config().get('tushare_token', '')


def get_watchlist():
    """获取监控股票池（优先从数据库读取）"""
    # 优先从数据库读取
    try:
        from core.database import get_watchlist_codes
        codes = get_watchlist_codes()
        if codes:
            return codes
    except Exception:
        pass
    
    # 其次从配置文件读取
    cfg = get_config()
    if 'watchlist' in cfg:
        return cfg['watchlist']
    
    # 最后返回空列表（避免硬编码）
    return []


def get_holdings():
    """获取实际持仓"""
    holdings_file = WORKSPACE / 'holdings.txt'
    if not holdings_file.exists():
        return {}
    holdings = {}
    try:
        with open(holdings_file, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#'):
                    # 支持格式: 600010.SH 或 600010.SH,3000,2.658
                    parts = line.split(',')
                    code = parts[0].strip()
                    if len(parts) >= 3:
                        holdings[code] = {
                            'shares': int(parts[1].strip()),
                            'cost': float(parts[2].strip()),
                        }
                    else:
                        holdings[code] = {}
    except Exception:
        pass
    return holdings


def get_scorer_weights():
    """获取评分权重"""
    cfg = get_config()
    return cfg.get('scorer_weights', {
        'trend': 25,
        'capital': 25,
        'position': 15,
        'volume': 15,
        'sector': 20,
    })
