"""
数据库子模块 - config
从 core/database.py 拆分而来
"""

import logging
from datetime import datetime

logger = logging.getLogger("core.db.config")

from core.db.connection import get_conn, _get_conn


def get_param(param_name, default=None):
    """获取策略参数"""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT param_value, param_type FROM strategy_params WHERE param_name=? ORDER BY version DESC LIMIT 1",
            (param_name,)
        ).fetchone()
        if not row:
            return default
        value, ptype = row
        if ptype == 'int':
            return int(value)
        elif ptype == 'float':
            return float(value)
        return value

def get_params_by_category(category):
    """按分类获取参数"""
    with get_conn() as conn:
        return conn.execute(
            "SELECT param_name, param_value, param_type, description FROM strategy_params WHERE category=? ORDER BY param_name",
            (category,)
        ).fetchall()

def update_param(param_name, param_value, description=None):
    """更新策略参数（自动递增版本）"""
    with get_conn() as conn:
        # 获取当前最大版本
        row = conn.execute(
            "SELECT MAX(version) FROM strategy_params WHERE param_name=?",
            (param_name,)
        ).fetchone()
        version = (row[0] or 0) + 1
        conn.execute(
            "INSERT INTO strategy_params (param_name, param_value, param_type, category, version, description) "
            "VALUES (?, ?, 'float', 'scoring', ?, ?)",
            (param_name, str(param_value), version, description)
        )

def get_config(key: str, default=None):
    """获取系统配置值
    
    Args:
        key: 配置键名
        default: 默认值（如果配置不存在）
    
    Returns:
        配置值（自动解析int/float/bool/list/dict）
    """
    from core.business_config import get as get_business_config
    return get_business_config(key, default)

def set_config(key: str, value, description: str = None):
    """设置系统配置值
    
    Args:
        key: 配置键名
        value: 配置值（支持str/int/float/bool/list/dict）
        description: 配置说明
    """
    import json
    
    # 转换为字符串存储
    if isinstance(value, (list, dict)):
        value_str = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, bool):
        value_str = 'true' if value else 'false'
    else:
        value_str = str(value)
    
    from core.business_config import set as set_business_config
    set_business_config(key, value_str, description)

def get_all_configs(prefix: str = None) -> dict:
    """获取所有配置
    
    Args:
        prefix: 配置键前缀过滤（如 'news_'）
    
    Returns:
        dict: {key: value}
    """
    from core.business_config import all as all_business_configs
    return all_business_configs(prefix)

def delete_config(key: str):
    """删除配置"""
    from core.business_config import delete
    delete(key)

def init_news_push_config():
    """初始化新闻推送默认配置"""
    defaults = {
        # 推送频率
        'news_check_interval_minutes': 15,
        'news_crawl_interval_minutes': 30,
        
        # 推送阈值
        'news_min_impact_score': 70,
        'news_duplicate_cooldown_hours': 4,
        
        # 高影响股价关键词
        'news_high_impact_keywords': [
            # 政策类
            '央行', '降准', '降息', '证监会', '新规', '政策',
            # 地缘类
            '战争', '冲突', '制裁', '封锁', '霍尔木兹', '伊朗', '美国', '中东',
            # 能源类
            '油价', '原油', '石油', '天然气', 'OPEC', '能源',
            # 行业类
            '固态电池', '锂电池', '新能源', 'AI', '人工智能', '算力', '芯片', '稀土', '有色', '钢铁', '煤炭', '化工',
            # 市场类
            '暴跌', '暴涨', '熔断', '停牌', '重组', '并购'
        ],
        
        # 持仓/监控股相关（动态从DB获取，这里只是开关）
        'news_push_for_watchlist': True,
        'news_push_for_holdings': True,
        
        # 推送格式
        'news_use_card_format': True,
        'news_show_impact_score': True,
        'news_show_related_stocks': True,
        
        # 时间限制
        'news_push_start_hour': 9,
        'news_push_end_hour': 16,
        'news_push_on_weekend': False,
    }
    
    for key, value in defaults.items():
        # 只设置不存在的配置
        if get_config(key) is None:
            set_config(key, value, f'新闻推送配置: {key}')
    
    return defaults

def set_system_flag(key: str, value: str) -> bool:
    """
    设置系统标志位
    
    用于任务间通信，如：
    - new_news_available: 1/0 表示是否有新新闻待分析
    - last_news_crawl_time: ISO格式时间戳
    """
    try:
        from core.business_config import set as set_business_config
        set_business_config(key, value)
        return True
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"set_system_flag failed: {e}")
        return False

def get_system_flag(key: str, default: str = '') -> str:
    """获取系统标志位"""
    try:
        from core.business_config import get_raw
        return get_raw(key, default)
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"get_system_flag failed: {e}")
        return default
