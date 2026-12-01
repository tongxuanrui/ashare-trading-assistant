# -*- coding: utf-8 -*-
"""
Level-2 数据存储
"""
import json
import logging
import datetime
from typing import Dict, List, Optional
from dataclasses import asdict
from pathlib import Path

logger = logging.getLogger(__name__)


class DataStorage:
    """Level-2 数据存储"""
    
    def __init__(self, data_dir: str = 'data/level2'):
        """
        初始化存储
        
        Args:
            data_dir: 数据存储目录
        """
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        
        # 内存缓存
        self.trans_buffer: List[Dict] = []
        self.order_buffer: List[Dict] = []
        self.buffer_size = 1000  # 缓存大小
    
    def save_trans(self, data: Dict):
        """保存逐笔成交数据"""
        self.trans_buffer.append(data)
        
        # 批量写入
        if len(self.trans_buffer) >= self.buffer_size:
            self._flush_trans()
    
    def save_order(self, data: Dict):
        """保存逐笔委托数据"""
        self.order_buffer.append(data)
        
        # 批量写入
        if len(self.order_buffer) >= self.buffer_size:
            self._flush_order()
    
    def _flush_trans(self):
        """刷新成交数据到文件"""
        if not self.trans_buffer:
            return
        
        date_str = datetime.datetime.now().strftime('%Y%m%d')
        file_path = self.data_dir / f'trans_{date_str}.jsonl'
        
        try:
            with open(file_path, 'a', encoding='utf-8') as f:
                for item in self.trans_buffer:
                    f.write(json.dumps(item, default=str) + '\n')
            
            logger.debug(f"Flushed {len(self.trans_buffer)} trans records")
            self.trans_buffer.clear()
            
        except Exception as e:
            logger.error(f"Flush trans error: {e}")
    
    def _flush_order(self):
        """刷新委托数据到文件"""
        if not self.order_buffer:
            return
        
        date_str = datetime.datetime.now().strftime('%Y%m%d')
        file_path = self.data_dir / f'order_{date_str}.jsonl'
        
        try:
            with open(file_path, 'a', encoding='utf-8') as f:
                for item in self.order_buffer:
                    f.write(json.dumps(item, default=str) + '\n')
            
            logger.debug(f"Flushed {len(self.order_buffer)} order records")
            self.order_buffer.clear()
            
        except Exception as e:
            logger.error(f"Flush order error: {e}")
    
    def close(self):
        """关闭存储，刷新剩余数据"""
        self._flush_trans()
        self._flush_order()
        logger.info("Data storage closed")
    
    def __del__(self):
        """析构时刷新数据"""
        self.close()
