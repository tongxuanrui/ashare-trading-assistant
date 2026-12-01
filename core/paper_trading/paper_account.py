"""模拟账户 — 虚拟资金+持仓+损益,跟踪K2.6建议的执行效果"""
import sqlite3, datetime, json

DB = './data/openclaw.db'

class PaperAccount:
    def __init__(self, initial_cash: float = 100000, name: str = 'default'):
        self.cash = initial_cash
        self.initial_cash = initial_cash
        self.name = name
        self.positions = {}  # {code: {shares, avg_cost, current_price, pnl}}
        self.trades = []     # [{code, action, price, shares, time, reason}]
        self._init_db()
        self._load()
    
    def _init_db(self):
        c = sqlite3.connect(DB)
        c.execute("""CREATE TABLE IF NOT EXISTS paper_account (
            name TEXT PRIMARY KEY, cash REAL, initial_cash REAL,
            positions TEXT, created_at TEXT, updated_at TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS paper_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account TEXT, code TEXT, action TEXT, price REAL,
            shares INTEGER, reason TEXT, pnl REAL, rec_id TEXT,
            created_at TEXT)""")
        c.commit()
        c.close()
    
    def _load(self):
        c = sqlite3.connect(DB)
        cur = c.execute("SELECT cash, positions FROM paper_account WHERE name=?", (self.name,))
        row = cur.fetchone()
        if row:
            self.cash = row[0]
            self.positions = json.loads(row[1]) if row[1] else {}
            cur2 = c.execute("SELECT initial_cash FROM paper_account WHERE name=?", (self.name,))
            r2 = cur2.fetchone()
            if r2 and r2[0]:
                self.initial_cash = r2[0]
        c.close()
    
    def _save(self):
        c = sqlite3.connect(DB)
        c.execute("""INSERT OR REPLACE INTO paper_account (name,cash,initial_cash,positions,updated_at)
            VALUES(?,?,?,?,?)""", (self.name, self.cash, self.initial_cash,
            json.dumps(self.positions), datetime.datetime.now().isoformat()))
        c.commit()
        c.close()
    
    def buy(self, code: str, price: float, shares: int, reason: str = '') -> bool:
        cost = price * shares
        commission = max(5, cost * 0.00025)  # 佣金万2.5,最低5元
        stamp = cost * 0.001 if code.startswith(('0','3','6')) else 0  # 印花税千一(卖方)
        total = cost + commission  # 买方无印花税
        
        if total > self.cash:
            return False
        
        self.cash -= total
        
        if code in self.positions:
            old = self.positions[code]
            old_shares = old['shares']
            old_cost = old['avg_cost']
            new_shares = old_shares + shares
            new_cost = (old_cost * old_shares + cost) / new_shares
            self.positions[code] = {'shares': new_shares, 'avg_cost': new_cost, 'current_price': price}
        else:
            self.positions[code] = {'shares': shares, 'avg_cost': price, 'current_price': price}
        
        self.trades.append({'code': code, 'action': 'BUY', 'price': price, 'shares': shares, 'time': datetime.datetime.now().isoformat(), 'reason': reason})
        self._save()
        self._log_trade(code, 'BUY', price, shares, reason, 0)
        return True
    
    def sell(self, code: str, price: float, shares: int = None, reason: str = '') -> bool:
        if code not in self.positions:
            return False
        pos = self.positions[code]
        shares = shares or pos['shares']
        if shares > pos['shares']:
            shares = pos['shares']
        
        revenue = price * shares
        commission = max(5, revenue * 0.00025)
        stamp = revenue * 0.001  # 卖方印花税
        pnl = (price - pos['avg_cost']) * shares
        
        self.cash += revenue - commission - stamp
        
        if shares >= pos['shares']:
            del self.positions[code]
        else:
            self.positions[code]['shares'] -= shares
        
        self.trades.append({'code': code, 'action': 'SELL', 'price': price, 'shares': shares, 'time': datetime.datetime.now().isoformat(), 'reason': reason})
        self._save()
        self._log_trade(code, 'SELL', price, shares, reason, pnl - commission - stamp)
        return True
    
    def _log_trade(self, code, action, price, shares, reason, pnl):
        c = sqlite3.connect(DB)
        c.execute("""INSERT INTO paper_trades (account, code, action, price, shares, reason, pnl, created_at)
            VALUES(?,?,?,?,?,?,?,?)""", (self.name, code, action, price, shares, reason, pnl, datetime.datetime.now().isoformat()))
        c.commit()
        c.close()
    
    def update_prices(self, prices: dict):
        """更新持仓现价 {code: price}"""
        for code, price in prices.items():
            if code in self.positions:
                self.positions[code]['current_price'] = price
    
    def total_value(self) -> float:
        pos_value = sum(p['shares'] * p['current_price'] for p in self.positions.values())
        return self.cash + pos_value
    
    def total_pnl(self) -> float:
        return self.total_value() - self.initial_cash
    
    def pnl_pct(self) -> float:
        return round(self.total_pnl() / self.initial_cash * 100, 2)
    
    def position_pct(self, code: str) -> float:
        if code not in self.positions: return 0
        p = self.positions[code]
        return p['shares'] * p['current_price'] / self.total_value() * 100
    
    def max_drawdown(self) -> float:
        """从峰值回撤%"""
        c = sqlite3.connect(DB)
        rows = c.execute("""SELECT pnl FROM paper_trades WHERE account=? ORDER BY id""", (self.name,)).fetchall()
        c.close()
        if not rows: return 0
        peak = 0; mdd = 0; running = 0
        for (pnl,) in rows:
            running += pnl or 0
            peak = max(peak, running)
            mdd = min(mdd, running - peak)
        return round(mdd / self.initial_cash * 100, 2) if self.initial_cash else 0
    
    def summary(self) -> dict:
        return {
            'name': self.name,
            'cash': round(self.cash, 2),
            'total_value': round(self.total_value(), 2),
            'pnl': round(self.total_pnl(), 2),
            'pnl_pct': self.pnl_pct(),
            'mdd': self.max_drawdown(),
            'positions': len(self.positions),
            'trade_count': len(self.trades),
            'win_rate': self._win_rate(),
        }
    
    def _win_rate(self) -> float:
        c = sqlite3.connect(DB)
        rows = c.execute("""SELECT pnl FROM paper_trades WHERE account=? AND action='SELL'""", (self.name,)).fetchall()
        c.close()
        if not rows: return 0
        wins = sum(1 for (pnl,) in rows if pnl and pnl > 0)
        return round(wins / len(rows) * 100, 1)


# 全局单例
_accounts = {}
def get_account(name='default', initial_cash=100000):
    if name not in _accounts:
        _accounts[name] = PaperAccount(initial_cash, name)
    return _accounts[name]

if __name__ == '__main__':
    a = get_account()
    a.buy('601899', 30.93, 1900, 'K2.6推荐:黄金避险')
    a.update_prices({'601899': 31.50})
    print(a.summary())
