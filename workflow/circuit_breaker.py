#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
熔断器系统 - 交易风险控制
基于ClaudeOps Circuit Breaker模式

三种状态：
- CLOSED: 正常交易（关闭状态，允许通过）
- OPEN: 熔断状态（打开状态，禁止交易）
- HALF_OPEN: 半开状态（试探性允许）
"""

import os
import sys
sys.stdout.reconfigure(encoding='utf-8')

import json
import sqlite3
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path


class CircuitState(Enum):
    """熔断器状态"""
    CLOSED = "closed"       # 正常
    OPEN = "open"          # 熔断
    HALF_OPEN = "half_open" # 半开试探


class CircuitBreaker:
    """
    交易熔断器
    
    触发条件：
    1. 连续错误次数 >= 3
    2. 当日错误率 >= 50%
    3. 单日亏损 >= 1000元
    
    冷却期：30分钟
    半开期：允许1次试探，成功则恢复，失败则重新熔断
    """
    
    # 熔断阈值
    CONSECUTIVE_ERRORS = 3      # 连续错误次数
    DAILY_ERROR_RATE = 0.50     # 日错误率50%
    DAILY_LOSS_LIMIT = 1000     # 单日亏损限额
    
    # 时间配置
    COOLDOWN_MINUTES = 30       # 冷却期30分钟
    HALF_OPEN_WINDOW = 10       # 半开窗口10分钟
    
    def __init__(self, db_path: str = "decisions.db"):
        self.db_path = db_path
        self.state_file = Path("memory") / "circuit_state.json"
        self._init_db()
        self._load_state()
    
    def _init_db(self):
        """初始化熔断记录表"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS circuit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                state_from TEXT NOT NULL,
                state_to TEXT NOT NULL,
                reason TEXT NOT NULL,
                consecutive_errors INTEGER DEFAULT 0,
                daily_error_rate REAL DEFAULT 0.0,
                daily_loss REAL DEFAULT 0.0
            )
        ''')
        
        conn.commit()
        conn.close()
    
    def _load_state(self):
        """加载当前状态"""
        if self.state_file.exists():
            with open(self.state_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                self.state = CircuitState(data.get('state', 'closed'))
                self.last_trigger_time = datetime.fromisoformat(data.get('last_trigger', '2000-01-01'))
                self.half_open_attempts = data.get('half_open_attempts', 0)
                self.consecutive_errors = data.get('consecutive_errors', 0)
        else:
            self.state = CircuitState.CLOSED
            self.last_trigger_time = datetime(2000, 1, 1)
            self.half_open_attempts = 0
            self.consecutive_errors = 0
    
    def _save_state(self):
        """保存当前状态"""
        self.state_file.parent.mkdir(exist_ok=True)
        with open(self.state_file, 'w', encoding='utf-8') as f:
            json.dump({
                'state': self.state.value,
                'last_trigger': self.last_trigger_time.isoformat(),
                'half_open_attempts': self.half_open_attempts,
                'consecutive_errors': self.consecutive_errors,
                'updated_at': datetime.now().isoformat()
            }, f, ensure_ascii=False, indent=2)
    
    def _record_event(self, state_from: str, state_to: str, reason: str,
                     consecutive: int = 0, error_rate: float = 0.0, loss: float = 0.0):
        """记录熔断事件"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO circuit_events 
            (state_from, state_to, reason, consecutive_errors, daily_error_rate, daily_loss)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (state_from, state_to, reason, consecutive, error_rate, loss))
        
        conn.commit()
        conn.close()
    
    def _get_today_stats(self) -> dict:
        """获取今日统计"""
        try:
            from decision_logger import DecisionLogger
            logger = DecisionLogger()
            stats = logger.get_stats(days=1)
            logger.close()
            return stats
        except:
            return {'total_decisions': 0, 'verified': 0, 'correct': 0, 'wrong': 0, 'accuracy': 0.0}
    
    def _check_should_trip(self) -> tuple[bool, str]:
        """
        检查是否应该熔断
        
        返回: (是否熔断, 原因)
        """
        stats = self._get_today_stats()
        
        if stats['total_decisions'] == 0:
            return False, "无决策记录"
        
        # 检查1：连续错误
        if self.consecutive_errors >= self.CONSECUTIVE_ERRORS:
            return True, f"连续错误{self.consecutive_errors}次"
        
        # 检查2：日错误率
        if stats['verified'] > 0 and stats['accuracy'] < (1 - self.DAILY_ERROR_RATE):
            return True, f"日错误率{(1-stats['accuracy'])*100:.1f}%"
        
        # 检查3：单日亏损（需要计算实际亏损）
        # 这个需要从决策记录中计算
        daily_loss = self._calculate_daily_loss()
        if daily_loss >= self.DAILY_LOSS_LIMIT:
            return True, f"单日亏损{daily_loss:.0f}元"
        
        return False, "正常"
    
    def _calculate_daily_loss(self) -> float:
        """计算今日实际亏损"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 检查表是否存在
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='decisions'")
            if not cursor.fetchone():
                conn.close()
                return 0.0
            
            today = datetime.now().strftime('%Y-%m-%d')
            cursor.execute('''
                SELECT price_at_decision, verification_price, decision_type
                FROM decisions
                WHERE date(decision_time) = date(?)
                AND verification_status = 'verified'
            ''', (today,))
            
            total_loss = 0.0
            for row in cursor.fetchall():
                decision_price, verify_price, decision_type = row
                if decision_price and verify_price:
                    # 买入建议：如果跌了就是错
                    if decision_type == 'buy' and verify_price < decision_price:
                        total_loss += (decision_price - verify_price) * 100  # 假设100股
                    # 卖出建议：如果涨了就是错
                    elif decision_type == 'sell' and verify_price > decision_price:
                        total_loss += (verify_price - decision_price) * 100
            
            conn.close()
            return total_loss
        except:
            return 0.0
    
    def _check_cooldown_expired(self) -> bool:
        """检查冷却期是否已过"""
        elapsed = datetime.now() - self.last_trigger_time
        return elapsed >= timedelta(minutes=self.COOLDOWN_MINUTES)
    
    def _check_half_open_expired(self) -> bool:
        """检查半开期是否已过"""
        elapsed = datetime.now() - self.last_trigger_time
        return elapsed >= timedelta(minutes=self.HALF_OPEN_WINDOW)
    
    def update(self, is_error: bool):
        """
        更新熔断器状态
        
        Args:
            is_error: 本次决策是否正确（True=错误，False=正确）
        """
        # 更新连续错误计数
        if is_error:
            self.consecutive_errors += 1
        else:
            self.consecutive_errors = 0
        
        # 状态机转换
        if self.state == CircuitState.CLOSED:
            # 检查是否需要熔断
            should_trip, reason = self._check_should_trip()
            if should_trip:
                self.state = CircuitState.OPEN
                self.last_trigger_time = datetime.now()
                self._record_event('closed', 'open', reason,
                                 self.consecutive_errors)
                print(f"🚨 熔断器触发！{reason}")
        
        elif self.state == CircuitState.OPEN:
            # 检查冷却期是否已过
            if self._check_cooldown_expired():
                self.state = CircuitState.HALF_OPEN
                self.half_open_attempts = 0
                self._record_event('open', 'half_open', '冷却期结束，进入半开试探')
                print("⏰ 冷却期结束，进入半开状态")
        
        elif self.state == CircuitState.HALF_OPEN:
            if is_error:
                # 试探失败，重新熔断
                self.state = CircuitState.OPEN
                self.last_trigger_time = datetime.now()
                self._record_event('half_open', 'open', '半开试探失败')
                print("❌ 半开试探失败，重新熔断")
            else:
                # 试探成功，恢复交易
                self.state = CircuitState.CLOSED
                self.consecutive_errors = 0
                self._record_event('half_open', 'closed', '半开试探成功，恢复正常')
                print("✅ 半开试探成功，恢复正常交易")
        
        self._save_state()
    
    def can_trade(self) -> tuple[bool, str]:
        """
        检查是否可以交易
        
        Returns:
            (是否可以交易, 原因说明)
        """
        # 先检查是否需要状态转换
        if self.state == CircuitState.OPEN:
            if self._check_cooldown_expired():
                self.state = CircuitState.HALF_OPEN
                self.half_open_attempts = 0
                self._record_event('open', 'half_open', '冷却期结束，进入半开试探')
                self._save_state()
                return True, "半开试探期，谨慎交易"
            else:
                remaining = self.COOLDOWN_MINUTES - (datetime.now() - self.last_trigger_time).seconds // 60
                return False, f"熔断中，还需{remaining}分钟"
        
        elif self.state == CircuitState.HALF_OPEN:
            return True, "半开试探期，谨慎交易"
        
        else:  # CLOSED
            # 检查是否需要熔断
            should_trip, reason = self._check_should_trip()
            if should_trip:
                self.state = CircuitState.OPEN
                self.last_trigger_time = datetime.now()
                self._record_event('closed', 'open', reason)
                self._save_state()
                return False, f"触发熔断：{reason}"
            
            return True, "正常交易"
    
    def get_status(self) -> dict:
        """获取熔断器状态"""
        can_trade, reason = self.can_trade()
        stats = self._get_today_stats()
        
        return {
            'state': self.state.value,
            'can_trade': can_trade,
            'reason': reason,
            'consecutive_errors': self.consecutive_errors,
            'daily_error_rate': (1 - stats['accuracy']) if stats['verified'] > 0 else 0,
            'daily_loss': self._calculate_daily_loss(),
            'last_trigger': self.last_trigger_time.isoformat() if self.state != CircuitState.CLOSED else None,
            'thresholds': {
                'consecutive_errors': self.CONSECUTIVE_ERRORS,
                'daily_error_rate': self.DAILY_ERROR_RATE,
                'daily_loss': self.DAILY_LOSS_LIMIT
            }
        }
    
    def reset(self):
        """手动重置熔断器（谨慎使用）"""
        old_state = self.state
        self.state = CircuitState.CLOSED
        self.consecutive_errors = 0
        self.half_open_attempts = 0
        self._record_event(old_state.value, 'closed', '手动重置')
        self._save_state()
        print("✅ 熔断器已手动重置")
    
    def close(self):
        """关闭连接"""
        self._save_state()


# ========== 便捷函数 ==========

def check_can_trade() -> tuple[bool, str]:
    """快速检查是否可以交易"""
    cb = CircuitBreaker()
    result = cb.can_trade()
    cb.close()
    return result


def get_circuit_status() -> dict:
    """获取熔断器状态"""
    cb = CircuitBreaker()
    status = cb.get_status()
    cb.close()
    return status


def update_circuit(is_error: bool):
    """更新熔断器状态"""
    cb = CircuitBreaker()
    cb.update(is_error)
    cb.close()


if __name__ == '__main__':
    print("="*60)
    print("🛡️ 熔断器系统测试")
    print("="*60)
    
    cb = CircuitBreaker()
    
    # 测试1：获取状态
    print("\n1️⃣ 当前状态:")
    status = cb.get_status()
    print(f"   状态: {status['state']}")
    print(f"   可交易: {status['can_trade']}")
    print(f"   原因: {status['reason']}")
    print(f"   连续错误: {status['consecutive_errors']}")
    
    # 测试2：检查交易权限
    print("\n2️⃣ 交易权限检查:")
    can_trade, reason = cb.can_trade()
    print(f"   结果: {'✅ 可以交易' if can_trade else '❌ 禁止交易'}")
    print(f"   原因: {reason}")
    
    # 测试3：模拟错误更新
    print("\n3️⃣ 模拟错误更新:")
    print("   模拟1次错误...")
    cb.update(is_error=True)
    print(f"   连续错误: {cb.consecutive_errors}")
    
    print("\n   模拟2次错误...")
    cb.update(is_error=True)
    print(f"   连续错误: {cb.consecutive_errors}")
    
    print("\n   模拟3次错误（应该触发熔断）...")
    cb.update(is_error=True)
    print(f"   状态: {cb.state.value}")
    
    # 测试4：重置
    print("\n4️⃣ 手动重置:")
    cb.reset()
    print(f"   状态: {cb.state.value}")
    
    cb.close()
    
    print("\n" + "="*60)
    print("✅ 测试完成！")
    print("="*60)
