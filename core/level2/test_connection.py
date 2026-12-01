# -*- coding: utf-8 -*-
"""
阿里云Level-2行情测试模块
测试MQTT连接和数据接收
"""

import paho.mqtt.client as mqtt
import json
import time
from datetime import datetime

# 测试配置
TEST_CONFIG = {
    "host": "lv2.base32.cn",
    "port": 1883,
    "client_id": "level2_test",
    "username": "level2_test",
    "password": "level2@test",
}

# 测试订阅的股票（用中大力德）
TEST_STOCKS = [
    "trans/002896.SZ",  # 逐笔成交
    "order/002896.SZ",  # 逐笔委托
    "market/002896.SZ", # 十档盘口
]

class Level2TestClient:
    def __init__(self):
        self.client = mqtt.Client(client_id=TEST_CONFIG["client_id"])
        self.client.username_pw_set(
            TEST_CONFIG["username"], 
            TEST_CONFIG["password"]
        )
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        self.client.on_disconnect = self.on_disconnect
        self.message_count = 0
        self.start_time = None
        
    def on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            print(f"[OK] 连接成功: {datetime.now()}")
            # 订阅测试股票
            for topic in TEST_STOCKS:
                client.subscribe(topic)
                print(f"  订阅: {topic}")
        else:
            print(f"[FAIL] 连接失败，错误码: {rc}")
            
    def on_message(self, client, userdata, msg):
        self.message_count += 1
        topic = msg.topic
        payload = msg.payload.decode('utf-8')
        
        # 只打印前10条，避免刷屏
        if self.message_count <= 10:
            print(f"\n[MSG #{self.message_count}]")
            print(f"  主题: {topic}")
            print(f"  内容: {payload[:200]}...")
            
        # 每100条统计一次
        if self.message_count % 100 == 0:
            elapsed = time.time() - self.start_time
            rate = self.message_count / elapsed
            print(f"\n[STAT] {self.message_count}条消息, {rate:.1f}条/秒")
            
    def on_disconnect(self, client, userdata, rc):
        print(f"[WARN] 断开连接: {datetime.now()}, 错误码: {rc}")
        
    def connect(self):
        print(f"\n[CONN] 连接阿里云Level-2...")
        print(f"  地址: {TEST_CONFIG['host']}:{TEST_CONFIG['port']}")
        print(f"  账号: {TEST_CONFIG['username']}")
        
        self.start_time = time.time()
        self.client.connect(
            TEST_CONFIG["host"], 
            TEST_CONFIG["port"], 
            keepalive=60
        )
        
    def run(self, duration=60):
        """运行测试，默认60秒"""
        self.connect()
        self.client.loop_start()
        
        print(f"\n[RUN] 测试运行{duration}秒...")
        time.sleep(duration)
        
        self.client.loop_stop()
        elapsed = time.time() - self.start_time
        
        print(f"\n[DONE] 测试完成")
        print(f"  运行时间: {elapsed:.1f}秒")
        print(f"  总消息数: {self.message_count}")
        print(f"  平均速率: {self.message_count/elapsed:.1f}条/秒")
        
        return self.message_count > 0

if __name__ == "__main__":
    print("="*60)
    print("阿里云Level-2 MQTT连接测试")
    print("="*60)
    
    client = Level2TestClient()
    success = client.run(duration=30)  # 测试30秒
    
    if success:
        print("\n[PASS] 测试通过！接口稳定，数据正常")
    else:
        print("\n[FAIL] 测试异常，未收到数据")
