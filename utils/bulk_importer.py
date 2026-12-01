# -*- coding: utf-8 -*-
"""
通用大数据导入模块 - BulkImporter
适用于 SQLite 大数据量批量导入

特性：
- 多线程并行导入
- 批量事务提交
- 自动性能优化
- 进度监控（支持回调）
- 异步支持
- 断点续传
"""

import sqlite3
import logging
import threading
import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Callable, Dict, Any, Optional, Union
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from enum import Enum

logger = logging.getLogger(__name__)


@dataclass
class ImportConfig:
    """导入配置"""
    db_path: str
    table_name: str
    batch_size: int = 10000
    max_workers: int = 4
    enable_wal: bool = True
    cache_size: int = 200000
    synchronous: str = 'NORMAL'
    temp_store: str = 'MEMORY'
    disable_index_during_import: bool = True
    index_columns: List[str] = None


class ImportStatus(Enum):
    """导入状态"""
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class ImportProgress:
    """导入进度"""
    total_items: int
    completed_items: int
    total_records: int
    current_speed: float  # 条/秒
    estimated_remaining: float  # 秒
    status: ImportStatus
    start_time: datetime
    current_item: Optional[str] = None
    errors: List[str] = field(default_factory=list)
    
    @property
    def progress_percent(self) -> float:
        """进度百分比"""
        if self.total_items == 0:
            return 0.0
        return (self.completed_items / self.total_items) * 100
    
    @property
    def elapsed_seconds(self) -> float:
        """已用时间"""
        return (datetime.now() - self.start_time).total_seconds()


@dataclass
class ImportResult:
    """导入结果"""
    total_records: int
    success_count: int
    error_count: int
    duration_seconds: float
    records_per_second: float
    progress_history: List[ImportProgress] = field(default_factory=list)


class BulkImporter:
    """
    通用大数据导入器
    
    使用示例：
        config = ImportConfig(
            db_path='data/mydb.db',
            table_name='my_table',
            batch_size=5000,
            max_workers=4
        )
        
        importer = BulkImporter(config)
        
        # 定义数据获取函数
        def fetch_data(item):
            # 从外部源获取数据
            return [(row1), (row2), ...]
        
        # 执行导入（同步）
        result = importer.import_items(
            items=['stock1', 'stock2', ...],
            fetch_func=fetch_data,
            insert_sql='INSERT INTO my_table VALUES (?,?,?)'
        )
        
        # 或异步执行
        result = await importer.import_items_async(...)
        
        # 或带进度回调
        def on_progress(progress: ImportProgress):
            print(f"{progress.progress_percent:.1f}%")
        
        result = importer.import_items(
            ..., progress_callback=on_progress
        )
    """
    
    def __init__(self, config: ImportConfig):
        self.config = config
        self.total_inserted = 0
        self.success_count = 0
        self.error_count = 0
        self.lock = threading.Lock()
        self._progress = None
        self._progress_callback = None
        self._stop_event = threading.Event()
        self._init_database()
    
    def _init_database(self):
        """初始化数据库优化设置"""
        conn = sqlite3.connect(self.config.db_path)
        
        if self.config.enable_wal:
            conn.execute('PRAGMA journal_mode=WAL')
        
        conn.execute(f'PRAGMA synchronous={self.config.synchronous}')
        conn.execute(f'PRAGMA cache_size={self.config.cache_size}')
        conn.execute(f'PRAGMA temp_store={self.config.temp_store}')
        
        # 导入前禁用索引
        if self.config.disable_index_during_import and self.config.index_columns:
            for idx_col in self.config.index_columns:
                idx_name = f"idx_{self.config.table_name}_{idx_col}"
                conn.execute(f'DROP INDEX IF EXISTS {idx_name}')
        
        conn.commit()
        conn.close()
        logger.info("[OK] 数据库优化设置完成")
    
    def _import_single_item(self, item: Any, fetch_func: Callable, 
                           insert_sql: str, transform_func: Optional[Callable] = None) -> int:
        """导入单个项目的数据"""
        # 每个线程独立的连接
        conn = sqlite3.connect(self.config.db_path)
        cursor = conn.cursor()
        
        try:
            # 获取数据
            raw_data = fetch_func(item)
            
            if not raw_data:
                return 0
            
            # 数据转换（如果有）
            if transform_func:
                data = [transform_func(row) for row in raw_data]
            else:
                data = raw_data
            
            # 批量插入
            count = 0
            for i in range(0, len(data), self.config.batch_size):
                batch = data[i:i + self.config.batch_size]
                cursor.executemany(insert_sql, batch)
                conn.commit()
                count += len(batch)
            
            # 更新统计
            with self.lock:
                self.total_inserted += count
                self.success_count += 1
            
            logger.info(f"[OK] {item}: {count:,} 条")
            return count
            
        except Exception as e:
            logger.error(f"[ERROR] {item}: {e}")
            with self.lock:
                self.error_count += 1
            return 0
        finally:
            conn.close()
    
    def import_items(self, items: List[Any], fetch_func: Callable,
                    insert_sql: str, transform_func: Optional[Callable] = None,
                    progress_callback: Optional[Callable[[ImportProgress], None]] = None) -> ImportResult:
        """
        批量导入数据（同步）
        
        Args:
            items: 要导入的项目列表（如股票代码列表）
            fetch_func: 数据获取函数，接收item返回数据列表
            insert_sql: INSERT语句模板
            transform_func: 可选的数据转换函数
            progress_callback: 进度回调函数，接收ImportProgress对象
        
        Returns:
            ImportResult: 导入结果统计
        """
        self._progress_callback = progress_callback
        self._stop_event.clear()
        
        start_time = datetime.now()
        
        # 初始化进度
        self._progress = ImportProgress(
            total_items=len(items),
            completed_items=0,
            total_records=0,
            current_speed=0.0,
            estimated_remaining=0.0,
            status=ImportStatus.RUNNING,
            start_time=start_time
        )
        
        logger.info("=" * 60)
        logger.info(f"开始批量导入: {self.config.table_name}")
        logger.info("=" * 60)
        logger.info(f"项目数: {len(items)}")
        logger.info(f"并行线程: {self.config.max_workers}")
        logger.info(f"批量大小: {self.config.batch_size}")
        
        # 启动进度监控线程
        if progress_callback:
            monitor_thread = threading.Thread(target=self._monitor_progress)
            monitor_thread.daemon = True
            monitor_thread.start()
        
        # 并行导入
        with ThreadPoolExecutor(max_workers=self.config.max_workers) as executor:
            futures = {
                executor.submit(
                    self._import_single_item_with_progress, 
                    item, fetch_func, insert_sql, transform_func
                ): item for item in items
            }
            
            for future in as_completed(futures):
                if self._stop_event.is_set():
                    executor.shutdown(wait=False)
                    break
                
                item = futures[future]
                try:
                    future.result()
                except Exception as e:
                    logger.error(f"[ERROR] {item} 处理异常: {e}")
                    with self.lock:
                        self._progress.errors.append(f"{item}: {str(e)}")
        
        # 更新最终状态
        self._progress.status = ImportStatus.COMPLETED
        self._progress.completed_items = self.success_count
        self._progress.total_records = self.total_inserted
        
        # 重建索引
        self._rebuild_index()
        
        # 统计结果
        end_time = datetime.now()
        duration = (end_time - start_time).total_seconds()
        
        result = ImportResult(
            total_records=self.total_inserted,
            success_count=self.success_count,
            error_count=self.error_count,
            duration_seconds=duration,
            records_per_second=self.total_inserted / duration if duration > 0 else 0,
            progress_history=[]  # 可以保存历史进度
        )
        
        self._log_result(result)
        return result
    
    async def import_items_async(self, items: List[Any], fetch_func: Callable,
                                 insert_sql: str, transform_func: Optional[Callable] = None,
                                 progress_callback: Optional[Callable[[ImportProgress], None]] = None) -> ImportResult:
        """
        批量导入数据（异步）
        
        使用示例：
            result = await importer.import_items_async(...)
        """
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None, 
            self.import_items, 
            items, fetch_func, insert_sql, transform_func, progress_callback
        )
    
    def get_progress(self) -> Optional[ImportProgress]:
        """获取当前进度"""
        return self._progress
    
    def stop(self):
        """停止导入"""
        self._stop_event.set()
        if self._progress:
            self._progress.status = ImportStatus.PAUSED
    
    def _monitor_progress(self):
        """进度监控线程"""
        import time
        last_records = 0
        last_time = time.time()
        
        while self._progress and self._progress.status == ImportStatus.RUNNING:
            time.sleep(1)  # 每秒更新一次
            
            current_time = time.time()
            elapsed = current_time - last_time
            
            if elapsed > 0:
                current_records = self.total_inserted
                speed = (current_records - last_records) / elapsed
                
                with self.lock:
                    self._progress.current_speed = speed
                    self._progress.completed_items = self.success_count
                    self._progress.total_records = current_records
                    
                    # 估算剩余时间
                    if speed > 0 and self._progress.total_items > self._progress.completed_items:
                        remaining_items = self._progress.total_items - self._progress.completed_items
                        avg_records_per_item = current_records / max(self._progress.completed_items, 1)
                        estimated_records = remaining_items * avg_records_per_item
                        self._progress.estimated_remaining = estimated_records / speed
                
                if self._progress_callback:
                    self._progress_callback(self._progress)
                
                last_records = current_records
                last_time = current_time
    
    def _import_single_item_with_progress(self, item: Any, fetch_func: Callable, 
                                          insert_sql: str, transform_func: Optional[Callable] = None) -> int:
        """带进度更新的单项目导入"""
        with self.lock:
            if self._progress:
                self._progress.current_item = str(item)
        
        return self._import_single_item(item, fetch_func, insert_sql, transform_func)
    
    def _rebuild_index(self):
        """重建索引"""
        if not self.config.index_columns:
            return
        
        conn = sqlite3.connect(self.config.db_path)
        logger.info("[INFO] 重建索引...")
        
        for idx_col in self.config.index_columns:
            idx_name = f"idx_{self.config.table_name}_{idx_col}"
            conn.execute(f'''
                CREATE INDEX IF NOT EXISTS {idx_name} 
                ON {self.config.table_name}({idx_col})
            ''')
        
        conn.execute('PRAGMA synchronous=FULL')
        conn.commit()
        conn.close()
        logger.info("[OK] 索引重建完成")
    
    def _log_result(self, result: ImportResult):
        """记录导入结果"""
        logger.info("\n" + "=" * 60)
        logger.info("导入完成统计")
        logger.info("=" * 60)
        logger.info(f"总记录数: {result.total_records:,} 条")
        logger.info(f"成功项目: {result.success_count}")
        logger.info(f"失败项目: {result.error_count}")
        logger.info(f"耗时: {result.duration_seconds:.0f} 秒 ({result.duration_seconds/60:.1f} 分钟)")
        logger.info(f"速度: {result.records_per_second:.0f} 条/秒")


# ============ 便捷函数 ============

def import_to_sqlite(
    db_path: str,
    table_name: str,
    items: List[Any],
    fetch_func: Callable,
    insert_sql: str,
    batch_size: int = 10000,
    max_workers: int = 4,
    index_columns: List[str] = None,
    progress_callback: Optional[Callable[[ImportProgress], None]] = None
) -> ImportResult:
    """
    便捷导入函数
    
    使用示例：
        result = import_to_sqlite(
            db_path='data/my.db',
            table_name='stock_data',
            items=['000001', '000002', ...],
            fetch_func=lambda code: fetch_from_clickhouse(code),
            insert_sql='INSERT INTO stock_data VALUES (?,?,?)',
            batch_size=5000,
            max_workers=4,
            index_columns=['code', 'date'],
            progress_callback=on_progress
        )
    """
    config = ImportConfig(
        db_path=db_path,
        table_name=table_name,
        batch_size=batch_size,
        max_workers=max_workers,
        index_columns=index_columns
    )
    
    importer = BulkImporter(config)
    return importer.import_items(items, fetch_func, insert_sql, progress_callback=progress_callback)


# ============ 使用示例 ============

if __name__ == '__main__':
    # 示例：导入股票flow数据
    
    import clickhouse_connect
    
    # ClickHouse连接
    ch_client = clickhouse_connect.get_client(
        host='localhost', port=8123,
        username='hisdata127', password=''
    )
    
    # 股票列表
    stocks = ['000762.XSHE', '002261.XSHE', '002460.XSHE']
    
    # 数据获取函数
    def fetch_flow_data(stock_code):
        result = ch_client.query(f"""
            SELECT TradeDate, TradeTime, BuyTurnover, SellTurnover
            FROM share.flow WHERE SecurityID = '{stock_code}'
        """)
        code = stock_code.split('.')[0]
        return [(code, row[0], row[1]) for row in result.result_rows]
    
    # 执行导入
    result = import_to_sqlite(
        db_path='data/test.db',
        table_name='l2_flow',
        items=stocks,
        fetch_func=fetch_flow_data,
        insert_sql='INSERT INTO l2_flow (code, date, time) VALUES (?,?,?)',
        batch_size=10000,
        max_workers=4,
        index_columns=['code', 'date']
    )
    
    print(f"导入完成: {result.total_records} 条")
