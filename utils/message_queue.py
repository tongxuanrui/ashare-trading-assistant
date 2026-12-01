"""
轻量级消息队列模块
第三轮改造 - 不改变现有核心文件

使用方式：
1. 如果Redis可用，使用Redis作为消息队列
2. 如果Redis不可用，回退到文件通信（现有方式）
3. 现有代码无需修改，通过配置启用
"""
import json
import time
import os
from typing import Optional, Callable, Any
from datetime import datetime

class MessageQueue:
    """轻量级消息队列 - 兼容现有文件通信"""
    
    def __init__(self, use_redis: bool = False):
        self.use_redis = use_redis
        self.redis_client = None
        
        if use_redis:
            try:
                import redis
                self.redis_client = redis.Redis(host='localhost', port=6379, db=0)
                self.redis_client.ping()
                print('[MQ] Redis连接成功')
            except Exception as e:
                print('[MQ] Redis连接失败，回退到文件模式: %s' % e)
                self.use_redis = False
        
        # 文件模式目录
        self.queue_dir = './queue'
        os.makedirs(self.queue_dir, exist_ok=True)
    
    def publish(self, channel: str, message: dict) -> bool:
        """发布消息"""
        try:
            if self.use_redis and self.redis_client:
                # Redis模式
                self.redis_client.publish(channel, json.dumps(message))
                return True
            else:
                # 文件模式（兼容现有）
                return self._publish_file(channel, message)
        except Exception as e:
            print('[MQ] 发布失败: %s' % e)
            return False
    
    def _publish_file(self, channel: str, message: dict) -> bool:
        """文件模式发布（兼容现有）"""
        try:
            filepath = os.path.join(self.queue_dir, '%s_%s.json' % (
                channel, 
                datetime.now().strftime('%Y%m%d_%H%M%S_%f')
            ))
            
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump({
                    'channel': channel,
                    'message': message,
                    'timestamp': datetime.now().isoformat()
                }, f, ensure_ascii=False)
            
            return True
        except Exception as e:
            print('[MQ] 文件发布失败: %s' % e)
            return False
    
    def subscribe(self, channel: str, callback: Callable[[dict], Any], 
                  blocking: bool = False, timeout: int = 5) -> Optional[dict]:
        """订阅消息"""
        try:
            if self.use_redis and self.redis_client:
                # Redis模式
                pubsub = self.redis_client.pubsub()
                pubsub.subscribe(channel)
                
                if blocking:
                    message = pubsub.get_message(timeout=timeout)
                    if message and message['type'] == 'message':
                        data = json.loads(message['data'])
                        return callback(data) if callback else data
                return None
            else:
                # 文件模式（兼容现有）
                return self._subscribe_file(channel, callback)
        except Exception as e:
            print('[MQ] 订阅失败: %s' % e)
            return None
    
    def _subscribe_file(self, channel: str, callback: Callable[[dict], Any]) -> Optional[dict]:
        """文件模式订阅（兼容现有）"""
        try:
            # 查找该频道最新的消息文件
            files = [f for f in os.listdir(self.queue_dir) if f.startswith(channel + '_')]
            if not files:
                return None
            
            # 按时间排序，取最新的
            files.sort(reverse=True)
            latest_file = os.path.join(self.queue_dir, files[0])
            
            with open(latest_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            # 处理完后删除（可选）
            # os.remove(latest_file)
            
            if callback:
                return callback(data.get('message', {}))
            return data.get('message', {})
            
        except Exception as e:
            print('[MQ] 文件订阅失败: %s' % e)
            return None
    
    def get(self, channel: str, count: int = 10):
        """Get messages from a channel (file-based polling version)"""
        import os
        channel_dir = os.path.join(self.queue_dir, channel)
        if not os.path.exists(channel_dir):
            return []
        files = sorted(os.listdir(channel_dir), key=lambda f: int(f.split('.')[0]) if f.split('.')[0].isdigit() else 0)
        messages = []
        for fn in files[:count]:
            fp = os.path.join(channel_dir, fn)
            try:
                with open(fp, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                messages.append(data.get('message', data))
                os.remove(fp)
            except Exception as e:
                print(f'[MQ] get error for {fn}: {e}')
        return messages

    def get_queue_status(self) -> dict:
        """获取队列状态"""
        status = {
            'mode': 'redis' if (self.use_redis and self.redis_client) else 'file',
            'redis_connected': self.redis_client is not None,
            'queue_dir': self.queue_dir
        }
        
        # 统计文件数量
        if os.path.exists(self.queue_dir):
            files = os.listdir(self.queue_dir)
            status['file_count'] = len(files)
        
        return status

    def start_polling(self, channel: str, callback, interval: int = 5):
        """Simple file-based polling for message queue compatibility"""
        import threading
        import time as _time
        
        def _poll():
            while True:
                try:
                    # Check for messages in the channel directory
                    messages = self.get(channel, count=10)
                    for msg in messages:
                        try:
                            callback(msg)
                        except Exception as e:
                            print(f'[MQ] Callback error: {e}')
                    if not messages:
                        _time.sleep(interval)
                except Exception as e:
                    print(f'[MQ] Poll error: {e}')
                    _time.sleep(interval)
        
        t = threading.Thread(target=_poll, daemon=True)
        t.start()
        self._poll_stop = threading.Event()
        return t

    def stop_polling(self):
        """Stop all polling threads"""
        if hasattr(self, '_poll_stop'):
            self._poll_stop.set()

# 全局实例（默认使用文件模式，不依赖Redis）
message_queue = MessageQueue(use_redis=False)


def get_mq():
    """Get global message queue instance"""
    return message_queue
