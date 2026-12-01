"""
数据库子模块 - 决策/选股/情绪/预警
从 core/db/analysis.py 拆分而来
"""

import logging
logger = logging.getLogger("core.db.analysis")

from core.db.connection import get_conn, _get_conn

def add_decision(code, name, action, price=None, score=None, reason=None, strategy=None):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO decisions (code, name, action, price, score, reason, strategy) "
            "VALUES (?,?,?,?,?,?,?)",
            (code, name, action, price, score, reason, strategy)
        )

def verify_decision(decision_id, result_1d=None, result_3d=None, result_5d=None, result_pnl=None, error_type=None):
    with get_conn() as conn:
        conn.execute(
            "UPDATE decisions SET verified=1, result_1d=?, result_3d=?, result_5d=?, result_pnl=?, error_type=? "
            "WHERE id=?",
            (result_1d, result_3d, result_5d, result_pnl, error_type, decision_id)
        )

def get_decisions(days=7, code=None):
    with get_conn() as conn:
        sql = "SELECT * FROM decisions WHERE ts >= date('now', ? || ' days') "
        params = [f"-{days}"]
        if code:
            sql += "AND code=? "
            params.append(code)
        sql += "ORDER BY ts DESC"
        return conn.execute(sql, params).fetchall()

def search_decisions(keyword):
    with get_conn() as conn:
        pattern = f"%{keyword}%"
        return conn.execute(
            "SELECT * FROM decisions WHERE reason LIKE ? ORDER BY ts DESC LIMIT 20",
            (pattern,)
        ).fetchall()

def add_sentiment(date_str, score, level, up_count=0, down_count=0,
                  limit_up=0, limit_down=0, main_flow=0.0, north_flow=0.0, raw_json=None):
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO daily_sentiment "
            "(date, score, level, up_count, down_count, limit_up, limit_down, main_flow, north_flow, raw_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (date_str, score, level, up_count, down_count, limit_up, limit_down,
             main_flow, north_flow, json.dumps(raw_json, ensure_ascii=False) if raw_json else None)
        )

def get_sentiment(days=30):
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM daily_sentiment WHERE date >= date('now', ? || ' days') ORDER BY date",
            (f"-{days}",)
        ).fetchall()

def get_sentiment_stats(days=30):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT AVG(score) as avg_score, MIN(score) as min_score, MAX(score) as max_score, "
            "COUNT(*) as days_count, "
            "SUM(CASE WHEN score >= 70 THEN 1 ELSE 0 END) as greedy_days, "
            "SUM(CASE WHEN score <= 30 THEN 1 ELSE 0 END) as fear_days "
            "FROM daily_sentiment WHERE date >= date('now', ? || ' days')",
            (f"-{days}",)
        ).fetchone()
        return dict(row) if row else {}

def add_pick(date_str, code, name, strategy, score=None, pct_chg=None):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO stock_picks (date, code, name, strategy, score, pct_chg) VALUES (?,?,?,?,?,?)",
            (date_str, code, name, strategy, score, pct_chg)
        )

def get_picks(days=30, strategy=None):
    with get_conn() as conn:
        sql = "SELECT * FROM stock_picks WHERE date >= date('now', ? || ' days') "
        params = [f"-{days}"]
        if strategy:
            sql += "AND strategy=? "
            params.append(strategy)
        sql += "ORDER BY date DESC, score DESC"
        return conn.execute(sql, params).fetchall()

def get_strategy_hit_rate(days=30):
    with get_conn() as conn:
        return conn.execute(
            "SELECT strategy, COUNT(*) as total, "
            "SUM(CASE WHEN result_1d > 0 THEN 1 ELSE 0 END) as hit_1d, "
            "AVG(result_1d) as avg_1d, AVG(result_3d) as avg_3d "
            "FROM stock_picks WHERE date >= date('now', ? || ' days') AND result_1d IS NOT NULL "
            "GROUP BY strategy ORDER BY avg_1d DESC",
            (f"-{days}",)
        ).fetchall()

def add_error(error_type, description, lesson=None, stock_code=None, stock_name=None, date_str=None):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO error_log (date, error_type, stock_code, stock_name, description, lesson) "
            "VALUES (?,?,?,?,?,?)",
            (date_str or datetime.now().strftime('%Y-%m-%d'), error_type, stock_code, stock_name, description, lesson)
        )

def get_errors(days=90, error_type=None):
    with get_conn() as conn:
        sql = "SELECT * FROM error_log WHERE ts >= date('now', ? || ' days') "
        params = [f"-{days}"]
        if error_type:
            sql += "AND error_type=? "
            params.append(error_type)
        sql += "ORDER BY ts DESC"
        return conn.execute(sql, params).fetchall()

def get_error_stats():
    with get_conn() as conn:
        return conn.execute(
            "SELECT error_type, COUNT(*) as count, "
            "SUM(CASE WHEN fixed=1 THEN 1 ELSE 0 END) as fixed_count "
            "FROM error_log GROUP BY error_type ORDER BY count DESC"
        ).fetchall()

def search_errors(keyword):
    with get_conn() as conn:
        pattern = f"%{keyword}%"
        return conn.execute(
            "SELECT * FROM error_log WHERE description LIKE ? OR lesson LIKE ? "
            "ORDER BY ts DESC LIMIT 20",
            (pattern, pattern)
        ).fetchall()

def add_strategy_perf(date_str, strategy, picks_count, hit_count, avg_return):
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO strategy_perf (date, strategy, picks_count, hit_count, avg_return) "
            "VALUES (?,?,?,?,?)",
            (date_str, strategy, picks_count, hit_count, avg_return)
        )

def record_intraday_alert(ts_code: str, current_price: float, current_pct: float) -> tuple:
    """记录盘中预警，检查相对于上次推送价格的变化
    
    规则：
    - 首次：相对于昨日收盘涨跌幅 >= alert_first_time_pct (默认2%)
    - 后续：相对于上次推送价格变化 >= alert_threshold_pct (默认1%)
    
    阈值可通过数据库 system_config 表配置：
    - alert_first_time_pct: 首次预警阈值
    - alert_threshold_pct: 后续预警阈值
    
    Args:
        ts_code: 股票代码
        current_price: 当前价格
        current_pct: 当前涨跌幅（相对于昨日收盘）
        
    Returns:
        tuple: (should_alert: bool, alert_pct: float)
            - should_alert: 是否需要推送
            - alert_pct: 相对于上次推送的变化幅度
    """
    try:
        # 从数据库读取阈值配置
        first_threshold = float(get_config('alert_first_time_pct', '2.0'))
        repeat_threshold = float(get_config('alert_threshold_pct', '1.0'))
        
        with get_conn() as conn:
            today = datetime.now().strftime('%Y-%m-%d')
            
            # 获取今天最后一次推送记录
            cursor = conn.execute(
                """SELECT last_price, pct_change FROM intraday_alerts 
                   WHERE ts_code = ? AND alert_date = ?
                   ORDER BY created_at DESC LIMIT 1""",
                (ts_code, today)
            )
            
            last_record = cursor.fetchone()
            
            if last_record:
                last_price = last_record['last_price'] or last_record['pct_change']  # 兼容旧数据
                if last_price and last_price > 0:
                    # 计算相对于上次推送价格的变化
                    price_change_pct = (current_price - last_price) / last_price * 100
                    
                    # 如果变化 < 阈值，不推送
                    if abs(price_change_pct) < repeat_threshold:
                        return False, price_change_pct
                    
                    # 变化 >= 阈值，更新记录并推送
                    conn.execute(
                        """INSERT INTO intraday_alerts 
                           (ts_code, alert_date, pct_change, last_price, created_at)
                           VALUES (?, ?, ?, ?, datetime('now','localtime'))""",
                        (ts_code, today, current_pct, current_price)
                    )
                    return True, price_change_pct
            
            # 今天首次推送（用昨日收盘价作为基准）
            # 检查是否达到首次推送阈值
            if abs(current_pct) < first_threshold:
                return False, current_pct
            
            conn.execute(
                """INSERT INTO intraday_alerts 
                   (ts_code, alert_date, pct_change, last_price, created_at)
                   VALUES (?, ?, ?, ?, datetime('now','localtime'))""",
                (ts_code, today, current_pct, current_price)
            )
            return True, current_pct
            
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"record_intraday_alert failed: {e}")
        # 出错时允许推送（避免漏报）
        return True, current_pct

def get_intraday_alerts(ts_code: str = None, date_str: str = None) -> list:
    """获取盘中预警记录
    
    Args:
        ts_code: 股票代码（可选）
        date_str: 日期（可选，默认今天）
        
    Returns:
        list: 预警记录列表
    """
    try:
        with get_conn() as conn:
            if date_str is None:
                date_str = datetime.now().strftime('%Y-%m-%d')
            
            if ts_code:
                cursor = conn.execute(
                    """SELECT * FROM intraday_alerts 
                       WHERE ts_code = ? AND alert_date = ?
                       ORDER BY created_at DESC""",
                    (ts_code, date_str)
                )
            else:
                cursor = conn.execute(
                    """SELECT * FROM intraday_alerts 
                       WHERE alert_date = ?
                       ORDER BY created_at DESC""",
                    (date_str,)
                )
            
            return [dict(row) for row in cursor.fetchall()]
            
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"get_intraday_alerts failed: {e}")
        return []
