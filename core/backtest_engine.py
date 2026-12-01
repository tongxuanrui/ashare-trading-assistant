"""
回测引擎模块
第四轮改造 - 验证建议准确性

功能：
1. 记录我的每条建议
2. 跟踪实际结果
3. 计算准确性
4. 生成改进报告

不改变现有核心文件，通过新增模块实现
"""
import sqlite3
import json
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any

class BacktestEngine:
    """回测引擎 - 验证建议准确性"""
    
    def __init__(self, db_path: str = './data/openclaw.db'):
        self.db_path = db_path
        self._init_db()
    
    def _init_db(self):
        """初始化回测数据库"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # 建议记录表
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS recommendations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
                recommendation_id TEXT UNIQUE,  -- 建议唯一ID
                agent_id TEXT,                   -- 哪个agent给出的建议
                recommendation_type TEXT,        -- 建议类型: buy/sell/hold/watch
                stock_code TEXT,                 -- 股票代码
                stock_name TEXT,                 -- 股票名称
                current_price REAL,              -- 当前价格
                target_price REAL,               -- 目标价格
                stop_loss_price REAL,            -- 止损价格
                confidence REAL,                 -- 置信度 0-1
                reasoning TEXT,                  -- 建议理由
                technical_signals TEXT,          -- 技术信号(JSON)
                market_context TEXT,             -- 市场环境
                expected_return REAL,            -- 预期收益
                expected_days INTEGER,           -- 预期持有天数
                
                -- 实际结果
                actual_result TEXT,              -- 实际结果: success/failure/pending
                actual_return REAL,              -- 实际收益
                actual_days INTEGER,             -- 实际持有天数
                exit_price REAL,                 -- 退出价格
                exit_reason TEXT,                -- 退出原因
                
                -- 评估
                accuracy_score REAL,             -- 准确性评分
                lesson_learned TEXT,             -- 经验教训
                
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # 创建索引
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_rec_stock ON recommendations(stock_code)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_rec_type ON recommendations(recommendation_type)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_rec_result ON recommendations(actual_result)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_rec_time ON recommendations(timestamp)')
        
        conn.commit()
        conn.close()
    
    def record_recommendation(self, 
                             agent_id: str,
                             rec_type: str,
                             stock_code: str,
                             stock_name: str,
                             current_price: float,
                             target_price: float = None,
                             stop_loss: float = None,
                             confidence: float = 0.5,
                             reasoning: str = None,
                             technical_signals: dict = None,
                             market_context: str = None,
                             expected_return: float = None,
                             expected_days: int = 5) -> str:
        """记录一条建议"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 生成唯一ID
            rec_id = 'REC_%s_%s' % (datetime.now().strftime('%Y%m%d_%H%M%S'), stock_code)
            
            cursor.execute('''
                INSERT INTO recommendations 
                (recommendation_id, agent_id, recommendation_type, stock_code, stock_name,
                 current_price, target_price, stop_loss_price, confidence, reasoning,
                 technical_signals, market_context, expected_return, expected_days)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                rec_id, agent_id, rec_type, stock_code, stock_name,
                current_price, target_price, stop_loss, confidence, reasoning,
                json.dumps(technical_signals) if technical_signals else None,
                market_context, expected_return, expected_days
            ))
            
            conn.commit()
            conn.close()
            
            print('[Backtest] 记录建议: %s %s %s' % (rec_id, rec_type, stock_code))
            return rec_id
            
        except Exception as e:
            print('[Backtest] 记录建议失败: %s' % e)
            return None
    
    def record_result(self,
                     rec_id: str,
                     actual_result: str,  # success/failure/partial
                     actual_return: float = None,
                     actual_days: int = None,
                     exit_price: float = None,
                     exit_reason: str = None,
                     lesson: str = None) -> bool:
        """记录建议的实际结果"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 计算准确性评分
            accuracy = self._calculate_accuracy(rec_id, actual_result, actual_return)
            
            cursor.execute('''
                UPDATE recommendations 
                SET actual_result = ?,
                    actual_return = ?,
                    actual_days = ?,
                    exit_price = ?,
                    exit_reason = ?,
                    accuracy_score = ?,
                    lesson_learned = ?,
                    updated_at = ?
                WHERE recommendation_id = ?
            ''', (
                actual_result, actual_return, actual_days, exit_price, exit_reason,
                accuracy, lesson, datetime.now().isoformat(), rec_id
            ))
            
            conn.commit()
            conn.close()
            
            print('[Backtest] 记录结果: %s -> %s (准确性: %.2f)' % (rec_id, actual_result, accuracy))
            return True
            
        except Exception as e:
            print('[Backtest] 记录结果失败: %s' % e)
            return False
    
    def _calculate_accuracy(self, rec_id: str, actual_result: str, actual_return: float) -> float:
        """计算准确性评分"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT expected_return, confidence 
                FROM recommendations 
                WHERE recommendation_id = ?
            ''', (rec_id,))
            
            row = cursor.fetchone()
            conn.close()
            
            if not row:
                return 0.0
            
            expected_return, confidence = row
            
            # 基础准确性
            if actual_result == 'success':
                base_score = 1.0
            elif actual_result == 'partial':
                base_score = 0.5
            else:
                base_score = 0.0
            
            # 收益匹配度
            if expected_return and actual_return:
                return_match = 1.0 - min(abs(expected_return - actual_return) / abs(expected_return), 1.0)
            else:
                return_match = 0.5
            
            # 综合评分
            accuracy = (base_score * 0.6 + return_match * 0.4) * confidence
            return round(accuracy, 2)
            
        except Exception as e:
            print('[Backtest] 计算准确性失败: %s' % e)
            return 0.0
    
    def get_performance_report(self, days: int = 30) -> Dict:
        """生成业绩报告"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            start_date = (datetime.now() - timedelta(days=days)).isoformat()
            
            # 总体统计
            cursor.execute('''
                SELECT 
                    COUNT(*) as total,
                    SUM(CASE WHEN actual_result = 'success' THEN 1 ELSE 0 END) as success,
                    SUM(CASE WHEN actual_result = 'failure' THEN 1 ELSE 0 END) as failure,
                    SUM(CASE WHEN actual_result = 'pending' THEN 1 ELSE 0 END) as pending,
                    AVG(accuracy_score) as avg_accuracy,
                    AVG(actual_return) as avg_return
                FROM recommendations
                WHERE timestamp >= ?
            ''', (start_date,))
            
            row = cursor.fetchone()
            total, success, failure, pending, avg_accuracy, avg_return = row
            
            # 按类型统计
            cursor.execute('''
                SELECT recommendation_type, 
                       COUNT(*) as count,
                       AVG(accuracy_score) as accuracy
                FROM recommendations
                WHERE timestamp >= ? AND actual_result IS NOT NULL
                GROUP BY recommendation_type
            ''', (start_date,))
            
            by_type = cursor.fetchall()
            
            conn.close()
            
            report = {
                'period': '%d days' % days,
                'total_recommendations': total or 0,
                'success': success or 0,
                'failure': failure or 0,
                'pending': pending or 0,
                'success_rate': (success / (success + failure) * 100) if (success + failure) > 0 else 0,
                'average_accuracy': avg_accuracy or 0,
                'average_return': avg_return or 0,
                'by_type': {t: {'count': c, 'accuracy': a} for t, c, a in by_type}
            }
            
            return report
            
        except Exception as e:
            print('[Backtest] 生成报告失败: %s' % e)
            return {}
    
    def get_pending_recommendations(self) -> List[Dict]:
        """获取待验证的建议"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT * FROM recommendations
                WHERE actual_result IS NULL OR actual_result = 'pending'
                ORDER BY timestamp DESC
            ''')
            
            columns = [description[0] for description in cursor.description]
            rows = cursor.fetchall()
            conn.close()
            
            results = []
            for row in rows:
                results.append(dict(zip(columns, row)))
            
            return results
            
        except Exception as e:
            print('[Backtest] 查询待验证建议失败: %s' % e)
            return []

# 全局实例
backtest_engine = BacktestEngine()
