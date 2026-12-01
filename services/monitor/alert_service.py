#!/usr/bin/env python3
"""
预警自动化服务
监控股票池，触发条件自动推送
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import sqlite3
import json
import logging
from datetime import datetime, timedelta
import time
from core.notification_gateway import enqueue_webhook
from core.tushare_proxy import get_proxy

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('./logs/alert_service.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger('alert.service')

DB_PATH = './data/openclaw.db'
FEISHU_WEBHOOK = None
TUSHARE_TOKEN = os.getenv('TUSHARE_TOKEN')

# 股票池及关键价位（动态计算，此处为初始值）
WATCHLIST = [
    ('002085', '万丰奥威'),
    ('002261', '拓维信息'),
    ('002896', '中大力德'),
    ('300170', '汉得信息'),
    ('600010', '包钢股份'),
    ('600206', '有研新材'),
    ('600536', '中国软件'),
    ('600595', '中孚实业'),
    ('601899', '紫金矿业'),
    ('603019', '中科曙光'),
    ('000762', '西藏矿业')
]

class AlertService:
    """预警自动化服务"""
    
    def __init__(self):
        self.pro = get_proxy()
        self.alerted_today = set()  # 今日已预警的股票
        
    def get_rt_data(self, code):
        """获取实时数据"""
        try:
            suffix = '.SH' if code.startswith('6') else '.SZ'
            df = self.pro.rt_k(ts_code=code+suffix)
            if len(df) > 0:
                latest = df.iloc[0]
                price = float(latest['close'])
                pre_close = float(latest['pre_close'])
                return {
                    'price': price,
                    'change': (price/pre_close-1)*100 if pre_close else 0,
                    'vol': float(latest.get('vol') or 0),
                    'high': float(latest.get('high') or price),
                    'low': float(latest.get('low') or price),
                }
        except:
            pass
        return None
    
    def calculate_ma20(self, code):
        """计算MA20"""
        try:
            suffix = '.SH' if code.startswith('6') else '.SZ'
            # 获取最近20日数据
            last_30d = (datetime.now() - timedelta(days=30)).strftime('%Y%m%d')
            today = datetime.now().strftime('%Y%m%d')
            df = self.pro.daily(ts_code=code+suffix, start_date=last_30d, end_date=today)
            if len(df) >= 20:
                df = df.sort_values('trade_date')
                closes = df['close'].tolist()
                ma20 = sum(closes[-20:]) / 20
                return ma20
        except Exception as e:
            logger.error(f'计算{code}的MA20失败: {e}')
        return None
    
    def check_key_levels(self):
        """检查关键价位"""
        alerts = []
        
        for code, name in WATCHLIST:
            try:
                realtime = self.get_rt_data(code)
                if not realtime:
                    continue

                price = realtime['price']
                change_pct = realtime['change']
                high = realtime['high']
                low = realtime['low']
                
                # 计算MA20
                ma20 = self.calculate_ma20(code)
                
                alert_key = f"{code}_{datetime.now().strftime('%Y%m%d')}"
                
                # 条件1: 接近MA20（±1.5%）
                if ma20 and abs(price - ma20) / ma20 < 0.015:
                    if alert_key + "_ma20" not in self.alerted_today:
                        direction = '上方' if price > ma20 else '下方'
                        alerts.append({
                            'type': '接近关键价位',
                            'subtype': f'MA20{direction}',
                            'code': code,
                            'name': name,
                            'price': price,
                            'ma20': round(ma20, 2),
                            'change': change_pct,
                            'message': f"{name}接近MA20({ma20:.2f})，当前{price}"
                        })
                        self.alerted_today.add(alert_key + "_ma20")
                
                # 条件2: 涨跌幅≥±5%
                if abs(change_pct) >= 5 and alert_key not in self.alerted_today:
                    alerts.append({
                        'type': '涨跌幅异常',
                        'code': code,
                        'name': name,
                        'price': price,
                        'change': change_pct,
                        'high': high,
                        'low': low,
                        'message': f"{name} 涨幅{change_pct:+.2f}%"
                    })
                    self.alerted_today.add(alert_key)
                
                # 条件3: 突破昨日高点（涨3%以上）
                if change_pct > 3 and alert_key + "_break" not in self.alerted_today:
                    alerts.append({
                        'type': '突破信号',
                        'subtype': '放量上涨',
                        'code': code,
                        'name': name,
                        'price': price,
                        'change': change_pct,
                        'high': high,
                        'message': f"{name} 上涨{change_pct:+.2f}%，关注突破"
                    })
                    self.alerted_today.add(alert_key + "_break")
                    
            except Exception as e:
                logger.error(f'检查{code}失败: {e}')
        
        return alerts
    
    def save_alert(self, alert):
        """保存预警到文件"""
        try:
            filepath = './memory/alert_pending.txt'
            with open(filepath, 'a', encoding='utf-8') as f:
                f.write(f"\n{'='*50}\n")
                f.write(f"时间: {datetime.now().strftime('%H:%M:%S')}\n")
                f.write(f"类型: {alert['type']}\n")
                if 'subtype' in alert:
                    f.write(f"子类型: {alert['subtype']}\n")
                f.write(f"股票: {alert['name']}({alert['code']})\n")
                f.write(f"价格: {alert['price']}\n")
                if 'ma20' in alert:
                    f.write(f"MA20: {alert['ma20']}\n")
                f.write(f"涨跌幅: {alert['change']:+.2f}%\n")
            logger.info(f'预警已保存: {alert["name"]}')
            return True
        except Exception as e:
            logger.error(f'保存预警失败: {e}')
        return False
    
    def notify_me(self, alert):
        """飞书通知我"""
        try:
            import requests
            
            if alert['type'] == '接近关键价位':
                emoji = '🎯'
                title = f"{emoji} {alert['subtype']} - {alert['name']}"
                content = [
                    {"tag": "text", "text": f"股票: {alert['name']}({alert['code']})\n"},
                    {"tag": "text", "text": f"当前价: {alert['price']}\n"},
                    {"tag": "text", "text": f"MA20: {alert.get('ma20', 'N/A')}\n"},
                    {"tag": "text", "text": f"涨跌幅: {alert['change']:+.2f}%\n"},
                    {"tag": "text", "text": "\n@童心 请分析是否有买入/卖出机会"}
                ]
            else:
                emoji = '📈' if alert['change'] > 0 else '📉'
                title = f"{emoji} {alert['type']} - {alert['name']}"
                content = [
                    {"tag": "text", "text": f"股票: {alert['name']}({alert['code']})\n"},
                    {"tag": "text", "text": f"价格: {alert['price']}\n"},
                    {"tag": "text", "text": f"涨跌幅: {alert['change']:+.2f}%\n"},
                    {"tag": "text", "text": "\n@童心 请分析是否有操作机会"}
                ]
            
            payload = {
                "msg_type": "post",
                "content": {
                    "post": {
                        "zh_cn": {
                            "title": title,
                            "content": [content]
                        }
                    }
                }
            }
            
            resp = enqueue_webhook(FEISHU_WEBHOOK, json=payload, source=__name__)
            if resp.status_code == 200:
                logger.info(f'通知发送成功: {alert["name"]}')
                return True
        except Exception as e:
            logger.error(f'发送通知失败: {e}')
        return False
    
    def run(self):
        """运行服务"""
        logger.info('=' * 50)
        logger.info('预警服务启动')
        logger.info('=' * 50)

        # 检查是否在交易时段
        now = datetime.now()
        if not (9 <= now.hour < 15):
            logger.info('非交易时段，跳过')
            return

        # 清空今日已预警记录（新的一天）
        today = datetime.now().strftime('%Y%m%d')
        if not hasattr(self, '_last_check_date') or self._last_check_date != today:
            self.alerted_today = set()
            self._last_check_date = today
            # 清空待处理文件
            open('./memory/alert_pending.txt', 'w').close()

        alerts = self.check_key_levels()

        if alerts:
            logger.info(f'发现 {len(alerts)} 条预警')
            for alert in alerts:
                # 保存到文件
                self.save_alert(alert)
                # 通知我
                self.notify_me(alert)
        else:
            logger.info('无预警')

if __name__ == '__main__':
    service = AlertService()
    service.run()
