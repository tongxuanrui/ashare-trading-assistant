# -*- coding: utf-8 -*-
"""
Level-2 MQTT 客户端
管理连接、订阅、数据接收
"""
import json
import logging
import datetime
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class Level2Client:
    """Level-2 MQTT 客户端"""
    
    # MQTT 配置
    BROKER = 'lv2.base32.cn'
    PORT = 1883
    
    def __init__(self, username: str, password: str, stocks: List[str]):
        """
        初始化客户端
        
        Args:
            username: MQTT账号
            password: MQTT密码
            stocks: 股票代码列表
        """
        self.username = username
        self.password = password
        self.stocks = stocks
        
        self.client = None
        self.is_connected = False
        self.subscribed_topics = set()
        
        # 回调函数
        self.on_order_callback: Optional[Callable] = None  # 逐笔委托回调
        self.on_trans_callback: Optional[Callable] = None  # 逐笔成交回调
        self.on_connect_callback: Optional[Callable] = None
        self.on_disconnect_callback: Optional[Callable] = None
        
    def connect(self) -> bool:
        """连接 MQTT 服务器"""
        try:
            from paho.mqtt import client as mqtt_client

            self.client = mqtt_client.Client(
                callback_api_version=mqtt_client.CallbackAPIVersion.VERSION2,
                client_id=self.username,
                reconnect_on_failure=False,
            )
            
            self.client.username_pw_set(self.username, self.password)
            self.client.on_connect = self._on_connect
            self.client.on_message = self._on_message
            self.client.on_disconnect = self._on_disconnect
            
            logger.info(f"Connecting to {self.BROKER}:{self.PORT}...")
            self.client.connect(self.BROKER, self.PORT, keepalive=60)
            
            # 启动网络循环（非阻塞）
            self.client.loop_start()
            return True
            
        except Exception as e:
            logger.error(f"Connection failed: {e}")
            return False
    
    def disconnect(self):
        """断开连接"""
        if self.client:
            self.client.loop_stop()
            self.client.disconnect()
            self.is_connected = False
            logger.info("Disconnected")
    
    def _on_connect(self, client, userdata, flags, rc, properties=None):
        """连接回调"""
        if rc == 0:
            self.is_connected = True
            logger.info(f"Connected successfully")
            
            # 订阅所有股票
            for stock in self.stocks:
                # 订阅逐笔成交和逐笔委托
                trans_topic = f'trans/{stock}'
                order_topic = f'order/{stock}'
                
                client.subscribe(trans_topic)
                client.subscribe(order_topic)
                
                self.subscribed_topics.add(trans_topic)
                self.subscribed_topics.add(order_topic)
                
                logger.info(f"Subscribed: {stock} (trans + order)")
            
            if self.on_connect_callback:
                self.on_connect_callback()
        else:
            logger.error(f"Connection failed with code: {rc}")
    
    def _on_message(self, client, userdata, msg):
        """消息回调"""
        try:
            topic = msg.topic
            payload = msg.payload.decode('utf-8')
            symbol = topic.partition('/')[2].upper()
            payload_symbol = payload.partition(',')[0].upper()
            if (symbol.partition('.')[0] != payload_symbol.partition('.')[0]
                    or ('.' in symbol and '.' in payload_symbol and symbol != payload_symbol)):
                logger.warning("Ignoring inconsistent Level-2 symbol on %s", topic)
                return
            if topic.startswith('trans/'):
                # 逐笔成交
                data = self._parse_trans(payload)
                if data and self.on_trans_callback:
                    self.on_trans_callback(data)
                    
            elif topic.startswith('order/'):
                # 逐笔委托
                data = self._parse_order(payload)
                if data and self.on_order_callback:
                    self.on_order_callback(data)
                    
        except Exception as e:
            logger.error("Level-2 message error: %s", e)
    
    def _on_disconnect(self, client, userdata, disconnect_flags, rc, properties=None):
        """MQTT 回调 API v2 在返回码前传入断开标志。"""
        self.is_connected = False
        logger.warning(f"Disconnected with code: {rc}")
        
        if self.on_disconnect_callback:
            self.on_disconnect_callback(rc)
    
    def _parse_trans(self, payload: str) -> Optional[Dict]:
        """解析逐笔成交数据"""
        # 格式: 代码,BSFlag,TradeTime,SubSeq,Price,Volume,SellNo,BuyNo
        parts = payload.split(',')
        if len(parts) < 8:
            return None
        
        try:
            return {
                'type': 'trans',
                'code': parts[0].split('.')[0],  # 去掉.SZ/.SH后缀
                'bs_flag': parts[1],  # B=买, S=卖, C=撤
                'time': parts[2],  # hhmmssmmm
                'sub_seq': int(parts[3]),
                'price': int(parts[4]) / 10000,  # 还原价格
                'volume': int(parts[5]),
                'sell_no': int(parts[6]),
                'buy_no': int(parts[7]),
                'timestamp': datetime.datetime.now()
            }
        except Exception as e:
            logger.error(f"Parse trans error: {e}")
            return None
    
    def _parse_order(self, payload: str) -> Optional[Dict]:
        """解析逐笔委托数据"""
        # 格式: 代码,交易日,时间,频道,序号,类型,方向,价格,数量
        parts = payload.split(',')
        if len(parts) < 9:
            return None
        
        try:
            return {
                'type': 'order',
                'code': parts[0].split('.')[0],
                'trade_day': parts[1],
                'time': parts[2],  # hhmmssmmm
                'channel': parts[3],
                'seq': int(parts[4]),
                'order_type': parts[5],  # A=正常, D=撤单
                'side': parts[6],  # B=买, S=卖
                'price': int(parts[7]) / 10000,
                'volume': int(parts[8]),
                'timestamp': datetime.datetime.now()
            }
        except Exception as e:
            logger.error(f"Parse order error: {e}")
            return None
    
    def set_callbacks(self, 
                      on_order: Optional[Callable] = None,
                      on_trans: Optional[Callable] = None,
                      on_connect: Optional[Callable] = None,
                      on_disconnect: Optional[Callable] = None):
        """设置回调函数"""
        self.on_order_callback = on_order
        self.on_trans_callback = on_trans
        self.on_connect_callback = on_connect
        self.on_disconnect_callback = on_disconnect
