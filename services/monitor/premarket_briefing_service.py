#!/usr/bin/env python3
"""
盘前简报自动生成服务
生成时间：每日9:00-9:25
功能：自动获取数据，生成盘前简报，推送到飞书
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import sqlite3
import json
import logging
from datetime import datetime, timedelta
from core.notification_gateway import enqueue_webhook
from core.tushare_proxy import get_proxy

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('./logs/premarket_service.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger('premarket.service')

# 配置
DB_PATH = './data/openclaw.db'
FEISHU_WEBHOOK = None
TUSHARE_TOKEN = os.getenv('TUSHARE_TOKEN')

# 股票池
WATCHLIST = [
    ('002085', '万丰奥威'), ('002261', '拓维信息'), ('002896', '中大力德'),
    ('300170', '汉得信息'), ('600010', '包钢股份'), ('600206', '有研新材'),
    ('600536', '中国软件'), ('600595', '中孚实业'), ('601899', '紫金矿业'),
    ('603019', '中科曙光'), ('000762', '西藏矿业')
]

class PremarketBriefingService:
    """盘前简报自动生成服务"""
    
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
    
    def get_market_overview(self, trade_date):
        """获取大盘概况"""
        try:
            # 上证指数
            df_sh = self.pro.index_daily(ts_code='000001.SH', trade_date=trade_date)
            sh_data = df_sh.iloc[0] if len(df_sh) > 0 else None
            
            # 深证成指
            df_sz = self.pro.index_daily(ts_code='399001.SZ', trade_date=trade_date)
            sz_data = df_sz.iloc[0] if len(df_sz) > 0 else None
            
            # 创业板指
            df_cy = self.pro.index_daily(ts_code='399006.SZ', trade_date=trade_date)
            cy_data = df_cy.iloc[0] if len(df_cy) > 0 else None
            
            return {
                'sh_close': sh_data['close'] if sh_data is not None else 0,
                'sh_change': sh_data['pct_chg'] if sh_data is not None else 0,
                'sz_change': sz_data['pct_chg'] if sz_data is not None else 0,
                'cy_change': cy_data['pct_chg'] if cy_data is not None else 0,
            }
        except Exception as e:
            logger.error(f'获取大盘数据失败: {e}')
            return {}
    
    def get_stock_performance(self, code, name, trade_date):
        """获取个股昨日表现"""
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
                    'vol': row['vol'] / 10000,
                    'amount': row['amount'] / 10000
                }
        except Exception as e:
            logger.error(f'获取{code}数据失败: {e}')
        return None
    
    def analyze_opportunities(self, performances):
        """分析建仓机会"""
        opportunities = []
        for p in performances:
            if p is None:
                continue
            # 简单规则：跌幅-2%到-5%且放量
            if -5 < p['change'] < -2:
                opportunities.append({
                    'code': p['code'],
                    'name': p['name'],
                    'close': p['close'],
                    'change': p['change'],
                    'reason': '回调企稳'
                })
        return opportunities
    
    def generate_briefing(self):
        """生成盘前简报"""
        trade_date = self.get_last_trade_date()
        logger.info(f'生成盘前简报，日期: {trade_date}')
        
        # 1. 大盘概况
        market = self.get_market_overview(trade_date)
        
        # 2. 股票池表现
        performances = []
        for code, name in WATCHLIST:
            p = self.get_stock_performance(code, name, trade_date)
            if p:
                performances.append(p)
        
        # 3. 排序
        performances.sort(key=lambda x: x['change'], reverse=True)
        
        # 4. 分析机会
        opportunities = self.analyze_opportunities(performances)
        
        # 5. 生成简报文本
        briefing = self.format_briefing(trade_date, market, performances, opportunities)
        
        return briefing
    
    def format_briefing(self, trade_date, market, performances, opportunities):
        """格式化简报"""
        lines = []
        lines.append(f'📊 {trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]} 盘前简报')
        lines.append('=' * 50)
        
        # 大盘概况
        lines.append('\n【大盘概况】')
        if market:
            sh_status = '🔴' if market.get('sh_change', 0) > 0 else '🟢'
            lines.append(f"上证指数: {market.get('sh_change', 0):+.2f}% {sh_status}")
            lines.append(f"深证成指: {market.get('sz_change', 0):+.2f}%")
            lines.append(f"创业板指: {market.get('cy_change', 0):+.2f}%")
        
        # 股票池表现
        lines.append('\n【股票池昨日表现】')
        lines.append('涨幅前三:')
        for p in performances[:3]:
            emoji = '🔴' if p['change'] > 0 else '🟢'
            lines.append(f"  {p['name']}({p['code']}): {p['change']:+.2f}% {emoji}")
        
        lines.append('\n跌幅前三:')
        for p in performances[-3:]:
            emoji = '🟢' if p['change'] < 0 else '🔴'
            lines.append(f"  {p['name']}({p['code']}): {p['change']:+.2f}% {emoji}")
        
        # 建仓机会
        lines.append('\n【潜在建仓机会】')
        if opportunities:
            for op in opportunities:
                lines.append(f"  {op['name']}({op['code']}): {op['change']:+.2f}% - {op['reason']}")
        else:
            lines.append('  暂无明确机会，等盘中信号')
        
        lines.append('\n【今日关注】')
        lines.append('  - 关注大盘开盘方向')
        lines.append('  - 监控股票池做T机会')
        lines.append('  - 等待明确建仓信号')
        
        lines.append('\n⚠️ 以上由系统自动生成，请审核后决策')
        
        return '\n'.join(lines)
    
    def send_to_feishu(self, content):
        """推送到飞书"""
        try:
            import requests
            payload = {
                "msg_type": "post",
                "content": {
                    "post": {
                        "zh_cn": {
                            "title": "📊 盘前简报（自动生成）",
                            "content": [[{"tag": "text", "text": content}]]
                        }
                    }
                }
            }
            resp = enqueue_webhook(FEISHU_WEBHOOK, json=payload, source=__name__)
            if resp.status_code == 200:
                logger.info('盘前简报推送成功')
                return True
            else:
                logger.error(f'推送失败: {resp.status_code}')
        except Exception as e:
            logger.error(f'推送异常: {e}')
        return False
    
    def save_to_file(self, content):
        """保存到文件"""
        try:
            filepath = './memory/briefing_today.txt'
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)
            logger.info(f'简报已保存到 {filepath}')
            return True
        except Exception as e:
            logger.error(f'保存失败: {e}')
            return False
    
    def run(self):
        """运行服务"""
        logger.info('=' * 50)
        logger.info('盘前简报服务启动')
        logger.info('=' * 50)
        
        briefing = self.generate_briefing()
        logger.info('简报生成完成')
        
        # 保存到文件
        if self.save_to_file(briefing):
            logger.info('简报已保存到 briefing_today.txt')
        
        logger.info('服务执行完成')

if __name__ == '__main__':
    service = PremarketBriefingService()
    service.run()
