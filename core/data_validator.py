"""
数据验证模块
第一阶段改造 - 数据验证机制
"""
import sqlite3
import os
from typing import Optional, Dict, Any
from datetime import datetime

class DataValidator:
    """数据验证器 - 确保所有数据都经过验证"""
    
    def __init__(self, db_path: str = './data/openclaw.db'):
        self.db_path = db_path
        self.validation_log = []
        
    def validate_price(self, code: str, price: float, source: str = 'unknown') -> bool:
        """验证股价数据"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 查询本地最新数据
            cursor.execute('''
                SELECT close FROM cache_daily 
                WHERE code = ? 
                ORDER BY trade_date DESC LIMIT 1
            ''', (code,))
            
            row = cursor.fetchone()
            conn.close()
            
            if row:
                db_price = row[0]
                # 允许±2%的误差
                diff_pct = abs(price - db_price) / db_price * 100
                
                if diff_pct <= 2:
                    self._log_validation(code, 'price', price, db_price, True, source)
                    return True
                else:
                    self._log_validation(code, 'price', price, db_price, False, source)
                    return False
            else:
                # 本地无数据，标记为需验证
                self._log_validation(code, 'price', price, None, False, source)
                return False
                
        except Exception as e:
            self._log_validation(code, 'price', price, None, False, source, str(e))
            return False
    
    def validate_with_query(self, code: str, data_type: str) -> Optional[Dict]:
        """主动查询验证数据"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            if data_type == 'daily':
                cursor.execute('''
                    SELECT * FROM cache_daily 
                    WHERE code = ? 
                    ORDER BY trade_date DESC LIMIT 1
                ''', (code,))
                row = cursor.fetchone()
                conn.close()
                
                if row:
                    return {
                        'code': code,
                        'trade_date': row[1],
                        'open': row[2],
                        'high': row[3],
                        'low': row[4],
                        'close': row[5],
                        'verified': True
                    }
            
            conn.close()
            return None
            
        except Exception as e:
            print('验证查询失败: %s' % e)
            return None
    
    def _log_validation(self, code: str, data_type: str, 
                       input_val: Any, db_val: Any, 
                       passed: bool, source: str, error: str = None):
        """记录验证日志"""
        self.validation_log.append({
            'timestamp': datetime.now().isoformat(),
            'code': code,
            'data_type': data_type,
            'input_value': input_val,
            'db_value': db_val,
            'passed': passed,
            'source': source,
            'error': error
        })
    
    def get_validation_stats(self) -> Dict:
        """获取验证统计"""
        total = len(self.validation_log)
        passed = sum(1 for log in self.validation_log if log['passed'])
        failed = total - passed
        
        return {
            'total_validations': total,
            'passed': passed,
            'failed': failed,
            'pass_rate': passed / total * 100 if total > 0 else 0
        }

# 全局验证器实例
validator = DataValidator()
