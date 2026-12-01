#!/usr/bin/env python3
"""
收盘复盘自动生成服务
生成时间：每日15:05
功能：生成全天复盘数据，保存到文件
"""

import sys
import os
sys.stdout = open(sys.stdout.fileno(), mode='w', encoding='utf-8', buffering=1)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import logging
from datetime import datetime, timedelta
from core.tushare_proxy import get_proxy

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('./logs/closing_service.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger('closing.service')

TUSHARE_TOKEN = os.getenv('TUSHARE_TOKEN')

# 股票池
WATCHLIST = [
    ('002085', '万丰奥威'), ('002261', '拓维信息'), ('002896', '中大力德'),
    ('300170', '汉得信息'), ('600010', '包钢股份'), ('600206', '有研新材'),
    ('600536', '中国软件'), ('600595', '中孚实业'), ('601899', '紫金矿业'),
    ('603019', '中科曙光'), ('000762', '西藏矿业')
]

class ClosingBriefingService:
    """收盘复盘服务"""
    
    def __init__(self):
        self.pro = get_proxy()
    
    def get_last_trade_date(self):
        """获取最近交易日"""
        today = datetime.now().strftime('%Y%m%d')
        start = (datetime.now() - timedelta(days=45)).strftime('%Y%m%d')
        df = self.pro.trade_cal(
            exchange='SSE', start_date=start, end_date=today
        )
        trade_dates = df[df['is_open']==1]['cal_date'].tolist()
        return trade_dates[-1] if trade_dates else today
    
    def get_market_summary(self, trade_date):
        """获取大盘全天数据"""
        try:
            df_sh = self.pro.index_daily(ts_code='000001.SH', trade_date=trade_date)
            sh = df_sh.iloc[0] if len(df_sh) > 0 else None
            
            df_sz = self.pro.index_daily(ts_code='399001.SZ', trade_date=trade_date)
            sz = df_sz.iloc[0] if len(df_sz) > 0 else None
            
            return {
                'sh_change': sh['pct_chg'] if sh is not None else 0,
                'sz_change': sz['pct_chg'] if sz is not None else 0,
            }
        except Exception as e:
            logger.error(f'获取大盘数据失败: {e}')
        return {}
    
    def get_stock_summary(self, code, name, trade_date):
        """获取个股全天数据"""
        try:
            suffix = '.SH' if code.startswith('6') else '.SZ'
            df = self.pro.daily(ts_code=code+suffix, trade_date=trade_date)
            if len(df) > 0:
                row = df.iloc[0]
                return {
                    'code': code,
                    'name': name,
                    'close': row['close'],
                    'change': row['pct_chg'],
                    'high': row['high'],
                    'low': row['low'],
                    'vol': row['vol'] / 10000,
                    'amount': row['amount'] / 10000
                }
        except Exception as e:
            logger.error(f'获取{code}失败: {e}')
        return None
    
    def generate_briefing(self):
        """生成收盘复盘"""
        trade_date = self.get_last_trade_date()
        logger.info(f'生成收盘复盘，日期: {trade_date}')
        
        lines = []
        lines.append(f'📊 {trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]} 收盘复盘')
        lines.append('=' * 50)
        
        # 1. 大盘全天
        lines.append('\n【大盘全天】')
        market = self.get_market_summary(trade_date)
        if market:
            lines.append(f"上证指数: {market.get('sh_change', 0):+.2f}%")
            lines.append(f"深证成指: {market.get('sz_change', 0):+.2f}%")
        
        # 2. 股票池全天表现
        lines.append('\n【股票池全天表现】')
        performances = []
        for code, name in WATCHLIST:
            p = self.get_stock_summary(code, name, trade_date)
            if p:
                performances.append(p)
        
        performances.sort(key=lambda x: x['change'], reverse=True)
        
        lines.append('涨幅前三:')
        for p in performances[:3]:
            lines.append(f"  {p['name']}({p['code']}): {p['change']:+.2f}% 成交{p['vol']:.0f}万手")
        
        lines.append('\n跌幅前三:')
        for p in performances[-3:]:
            lines.append(f"  {p['name']}({p['code']}): {p['change']:+.2f}% 成交{p['vol']:.0f}万手")
        
        # 3. 资金流向（L2）
        lines.append('\n【资金流向】')
        lines.append('  待查询L2数据补充')
        
        # 4. 今日操作回顾
        lines.append('\n【今日操作回顾】')
        lines.append('  待补充实际交易记录')
        
        # 5. 明日预判
        lines.append('\n【明日预判待分析】')
        lines.append('  - 大盘趋势判断')
        lines.append('  - 板块轮动预判')
        lines.append('  - 明日建仓计划')
        
        lines.append('\n⚠️ 以上由系统自动生成，请分析后决策')
        
        return '\n'.join(lines)
    
    def save_to_file(self, content):
        """保存到文件"""
        try:
            filepath = './memory/closing_briefing.txt'
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)
            logger.info(f'收盘复盘已保存到 {filepath}')
            return True
        except Exception as e:
            logger.error(f'保存失败: {e}')
            return False
    
    def run(self):
        """运行服务"""
        logger.info('=' * 50)
        logger.info('收盘复盘服务启动')
        logger.info('=' * 50)
        
        briefing = self.generate_briefing()
        if self.save_to_file(briefing):
            logger.info('收盘复盘生成完成')
        
        logger.info('服务执行完成')

if __name__ == '__main__':
    service = ClosingBriefingService()
    service.run()
