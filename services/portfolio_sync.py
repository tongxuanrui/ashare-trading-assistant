"""
持仓截图识别与同步模块

功能：
1. OCR识别持仓截图中的股票信息
2. 对比数据库中的current_holdings
3. 增量更新（不覆盖历史）
4. 自动生成交易记录
"""

import re
import json
import logging
from datetime import datetime
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass
class HoldingInfo:
    """持仓信息数据结构"""
    code: str           # 股票代码
    name: str           # 股票名称
    quantity: int       # 持仓数量
    cost_price: float   # 成本价
    current_price: float = 0.0  # 当前价（可选）
    market_value: float = 0.0   # 市值（可选）
    
    def to_dict(self) -> Dict:
        return {
            'code': self.code,
            'name': self.name,
            'quantity': self.quantity,
            'cost_price': self.cost_price,
            'current_price': self.current_price,
            'market_value': self.market_value,
        }


class PortfolioOCRParser:
    """持仓截图OCR解析器"""
    
    # 股票代码匹配模式
    CODE_PATTERNS = [
        r'(\d{6})',  # 6位数字
        r'(\d{6})\.?(SZ|sz|SH|sh)?',  # 带后缀
    ]
    
    # 常见股票名称关键词（用于验证）
    STOCK_KEYWORDS = [
        '股份', '科技', '能源', '电力', '银行', '证券', '保险', '稀土',
        '航天', '航空', '石油', '石化', '中铁', '中车', '中核',
        '茅台', '五粮液', '比亚迪', '宁德', '隆基', '通威',
    ]
    
    @classmethod
    def parse_text(cls, text: str) -> List[HoldingInfo]:
        """
        从OCR文本中解析持仓信息
        
        Args:
            text: OCR识别的原始文本
            
        Returns:
            List[HoldingInfo]: 解析出的持仓列表
        """
        holdings = []
        lines = text.strip().split('\n')
        
        for line in lines:
            holding = cls._parse_line(line)
            if holding:
                holdings.append(holding)
        
        return holdings
    
    @classmethod
    def _parse_line(cls, line: str) -> Optional[HoldingInfo]:
        """解析单行文本 - 适配同花顺/东方财富持仓截图格式"""
        line = line.strip()
        if not line:
            return None
        
        # 尝试匹配股票代码（6位数字）
        code_match = re.search(r'(\d{6})', line)
        if not code_match:
            return None
        
        code = code_match.group(1)
        
        # 判断市场
        if code.startswith('6'):
            ts_code = f"{code}.SH"
        elif code.startswith('0') or code.startswith('3'):
            ts_code = f"{code}.SZ"
        else:
            return None
        
        # 提取所有数字（包括小数）
        numbers = re.findall(r'(\d+\.?\d*)', line)
        if len(numbers) < 2:
            return None
        
        try:
            # 同花顺格式：代码 名称 成本价 现价 盈亏比例 持仓数量 可用数量
            # 东方财富格式类似
            
            # 找出所有带小数的数字（价格）
            prices = []
            integers = []
            for n in numbers:
                if '.' in n:
                    prices.append(float(n))
                else:
                    val = int(n)
                    # 排除股票代码本身
                    if val != int(code):
                        integers.append(val)
            
            if not prices:
                return None
            
            # 成本价通常是第一个价格（在代码后面）
            cost_price = prices[0]
            
            # 持仓数量：找大于1000的整数（排除百分比、小数字）
            # 或者找最大的合理整数（小于1亿）
            quantity = 0
            for i in sorted(integers, reverse=True):
                if 100 <= i < 100000000:
                    quantity = i
                    break
            
            # 如果没找到，尝试其他方式
            if quantity == 0:
                # 可能是截图格式不同，尝试倒数第2个整数（通常是持仓数量）
                if len(integers) >= 2:
                    quantity = integers[-2]
            
            if quantity == 0:
                return None
            
            # 提取股票名称（代码后面的中文）
            name = cls._extract_name(line, code)
            
            return HoldingInfo(
                code=ts_code,
                name=name,
                quantity=quantity,
                cost_price=cost_price,
            )
        except Exception as e:
            logger.warning(f"解析行失败: {line}, 错误: {e}")
            return None
    
    @classmethod
    def _extract_name(cls, line: str, code: str) -> str:
        """从行中提取股票名称"""
        # 移除代码
        name_part = line.replace(code, '').strip()
        
        # 尝试提取中文字符
        chinese = re.findall(r'[\u4e00-\u9fff]+', name_part)
        if chinese:
            # 返回最长的中文片段（通常是股票名称）
            return max(chinese, key=len)
        
        return "未知"


class PortfolioSyncManager:
    """持仓同步管理器"""
    
    def __init__(self, db_path: str = None):
        if db_path is None:
            import sys
            sys.path.insert(0, '.')
            from core.database import DB_PATH
            db_path = str(DB_PATH)
        self.db_path = db_path
    
    def _get_connection(self):
        from core.l2_pg import connect_compat
        return connect_compat()
    
    def get_current_holdings(self, owner: str = 'default') -> List[Dict]:
        """获取数据库中的当前持仓"""
        conn = self._get_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT code,name,quantity,cost_price,updated_at
            FROM current_positions
            WHERE quantity > 0 AND owner = ?
            ORDER BY code
        ''', (owner,))
        
        rows = cursor.fetchall()
        conn.close()
        
        holdings = []
        for row in rows:
            holdings.append({
                'code': row[0],
                'name': row[1],
                'quantity': row[2],
                'cost_price': row[3],
                'updated_at': row[4],
            })
        
        return holdings
    
    def sync_holdings(self, parsed_holdings: List[HoldingInfo], 
                      owner: str = 'default') -> Dict:
        """
        同步持仓到数据库（增量更新）
        
        Args:
            parsed_holdings: OCR解析出的持仓列表
            owner: 持仓所有者标识
            
        Returns:
            Dict: 同步结果报告
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        
        # 获取现有持仓
        existing = {h['code']: h for h in self.get_current_holdings(owner)}
        
        # 解析出的持仓
        parsed = {h.code: h for h in parsed_holdings}
        
        changes = {
            'added': [],      # 新增
            'increased': [],  # 加仓
            'decreased': [],  # 减仓
            'closed': [],     # 清仓
            'unchanged': [],  # 无变化
        }
        
        now = datetime.now().isoformat()
        
        # 1. 处理截图中有的股票
        for code, holding in parsed.items():
            if code not in existing:
                # 新增持仓
                self._add_holding(cursor, holding, owner, now)
                self._record_trade(cursor, holding, 'BUY', holding.quantity,
                                  holding.cost_price, now, owner)
                changes['added'].append({
                    'code': code,
                    'name': holding.name,
                    'quantity': holding.quantity,
                    'cost': holding.cost_price,
                })
            else:
                # 已有持仓，检查变化
                old = existing[code]
                qty_diff = holding.quantity - old['quantity']
                
                if qty_diff > 0:
                    # 加仓
                    self._update_holding(cursor, holding, owner, now)
                    self._record_trade(cursor, holding, 'ADD', qty_diff,
                                      holding.cost_price, now, owner)
                    changes['increased'].append({
                        'code': code,
                        'name': holding.name,
                        'old_qty': old['quantity'],
                        'new_qty': holding.quantity,
                        'added': qty_diff,
                    })
                elif qty_diff < 0:
                    # 减仓
                    self._update_holding(cursor, holding, owner, now)
                    self._record_trade(cursor, holding, 'REDUCE', abs(qty_diff),
                                      holding.cost_price, now, owner)
                    changes['decreased'].append({
                        'code': code,
                        'name': holding.name,
                        'old_qty': old['quantity'],
                        'new_qty': holding.quantity,
                        'reduced': abs(qty_diff),
                    })
                else:
                    # 数量不变，可能成本价调整
                    if abs(holding.cost_price - old['cost_price']) > 0.001:
                        self._update_holding(cursor, holding, owner, now)
                    changes['unchanged'].append({
                        'code': code,
                        'name': holding.name,
                        'quantity': holding.quantity,
                    })
        
        # 2. 处理截图中没有但数据库有的股票（清仓）
        for code, old in existing.items():
            if code not in parsed:
                self._close_holding(cursor, code, owner, now)
                self._record_trade(cursor, 
                                  HoldingInfo(code, old['name'], old['quantity'], 
                                             old['cost_price']),
                                  'SELL', old['quantity'], old.get('current_price', 0), now, owner)
                changes['closed'].append({
                    'code': code,
                    'name': old['name'],
                    'quantity': old['quantity'],
                })
        
        conn.commit()
        conn.close()
        
        return {
            'success': True,
            'timestamp': now,
            'owner': owner,
            'changes': changes,
            'summary': {
                'added': len(changes['added']),
                'increased': len(changes['increased']),
                'decreased': len(changes['decreased']),
                'closed': len(changes['closed']),
                'unchanged': len(changes['unchanged']),
            }
        }
    
    def _add_holding(self, cursor, holding: HoldingInfo, owner: str, timestamp: str):
        """添加新持仓"""
        cursor.execute('''
            INSERT INTO current_positions(
                owner,code,name,quantity,cost_price,source,
                confirmed_at,updated_at
            )
            VALUES(?,?,?,?,?,'portfolio_sync',?,?)
            ON CONFLICT(owner,code) DO UPDATE SET
              name=excluded.name,quantity=excluded.quantity,
              cost_price=excluded.cost_price,source=excluded.source,
              confirmed_at=excluded.confirmed_at,
              updated_at=excluded.updated_at
        ''', (
            owner, holding.code, holding.name, holding.quantity,
            holding.cost_price, timestamp, timestamp
        ))
    
    def _update_holding(self, cursor, holding: HoldingInfo, owner: str, timestamp: str):
        """更新持仓"""
        cursor.execute('''
            UPDATE current_positions
            SET quantity=?,cost_price=?,name=?,source='portfolio_sync',
                confirmed_at=?,updated_at=?
            WHERE code=? AND owner=?
        ''', (holding.quantity, holding.cost_price, holding.name, timestamp,
              timestamp, holding.code, owner))
    
    def _close_holding(self, cursor, code: str, owner: str, timestamp: str):
        """清仓（将数量设为0，但不删除记录）"""
        cursor.execute('''
            UPDATE current_positions
            SET quantity=0,source='portfolio_sync',
                confirmed_at=?,updated_at=?
            WHERE code=? AND owner=?
        ''', (timestamp, timestamp, code, owner))
    
    def _record_trade(self, cursor, holding: HoldingInfo, trade_type: str,
                     quantity: int, price: float, timestamp: str,
                     owner: str):
        """记录交易"""
        cursor.execute('''
            INSERT INTO holdings(
                ts,code,name,action,quantity,price,cost_price,
                reason,owner
            )
            VALUES(?,?,?,?,?,?,?,?,?)
        ''', (
            timestamp, holding.code, holding.name, trade_type.lower(),
            quantity, price, holding.cost_price,
            'portfolio_sync', owner
        ))


# 便捷函数
def parse_portfolio_text(text: str) -> List[HoldingInfo]:
    """解析持仓文本"""
    return PortfolioOCRParser.parse_text(text)


def sync_portfolio(holdings: List[HoldingInfo], owner: str = 'default') -> Dict:
    """同步持仓到数据库"""
    manager = PortfolioSyncManager()
    return manager.sync_holdings(holdings, owner)


def get_portfolio_summary(owner: str = 'default') -> Dict:
    """获取持仓汇总"""
    manager = PortfolioSyncManager()
    holdings = manager.get_current_holdings()
    
    total_cost = sum(h['quantity'] * h['cost_price'] for h in holdings)
    total_market = sum(h['quantity'] * h.get('current_price', h['cost_price']) 
                       for h in holdings)
    
    return {
        'holdings_count': len(holdings),
        'total_cost': round(total_cost, 2),
        'total_market': round(total_market, 2),
        'unrealized_pnl': round(total_market - total_cost, 2),
        'unrealized_pnl_pct': round((total_market - total_cost) / total_cost * 100, 2) if total_cost > 0 else 0,
        'holdings': holdings,
    }


if __name__ == '__main__':
    # 测试
    test_text = """
    600010 包钢股份 2.627 2.88 10000
    002261 拓维信息 34.67 35.22 500
    600206 有研新材 15.23 15.50 2000
    """
    
    holdings = parse_portfolio_text(test_text)
    for h in holdings:
        print(f"{h.code} {h.name} 成本:{h.cost_price} 数量:{h.quantity}")
