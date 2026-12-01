"""
数据质量监控系统

监控数据完整性、准确性、及时性
"""
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass
from enum import Enum

logger = logging.getLogger(__name__)


class DataQualityLevel(Enum):
    """数据质量等级"""
    EXCELLENT = "优秀"
    GOOD = "良好"
    WARNING = "警告"
    CRITICAL = "严重"


@dataclass
class DataQualityReport:
    """数据质量报告"""
    check_time: datetime
    overall_level: DataQualityLevel
    overall_score: float  # 0-100
    issues: List[Dict]
    details: Dict[str, Dict]
    
    def to_dict(self) -> Dict:
        return {
            'check_time': self.check_time.isoformat(),
            'overall_level': self.overall_level.value,
            'overall_score': f"{self.overall_score:.1f}",
            'issue_count': len(self.issues),
            'issues': self.issues,
            'details': self.details
        }


class DataQualityMonitor:
    """
    数据质量监控器
    
    监控各类数据的完整性、准确性、及时性
    """
    
    # 数据表配置
    DATA_TABLES = {
        'cache_daily': {
            'name': '日线行情缓存',
            'required_fields': ['ts_code', 'trade_date', 'open', 'high', 'low', 'close', 'vol'],
            'update_frequency': 'daily',
            'max_delay_hours': 24
        },
        'cache_moneyflow': {
            'name': '资金流向缓存',
            'required_fields': ['ts_code', 'trade_date', 'main_net'],
            'update_frequency': 'daily',
            'max_delay_hours': 24
        },
        'cache_daily_basic': {
            'name': '每日指标缓存',
            'required_fields': ['ts_code', 'trade_date', 'pe', 'pb'],
            'update_frequency': 'daily',
            'max_delay_hours': 24
        },
        'news_records': {
            'name': '新闻记录',
            'required_fields': ['id', 'title', 'content', 'publish_time', 'source'],
            'update_frequency': 'realtime',
            'max_delay_hours': 1
        },
        'holdings': {
            'name': '持仓记录',
            'required_fields': ['code', 'name', 'quantity', 'cost_price'],
            'update_frequency': 'manual',
            'max_delay_hours': None
        },
        'watchlist': {
            'name': '监控股票池',
            'required_fields': ['code', 'name'],
            'update_frequency': 'manual',
            'max_delay_hours': None
        }
    }
    
    def __init__(self):
        """初始化监控器"""
        self.issues: List[Dict] = []
        self.details: Dict[str, Dict] = {}
    
    def run_full_check(self) -> DataQualityReport:
        """
        运行完整数据质量检查
        
        Returns:
            数据质量报告
        """
        logger.info("开始数据质量检查...")
        self.issues = []
        self.details = {}
        
        # 检查各项数据
        self._check_table_integrity()
        self._check_data_freshness()
        self._check_data_completeness()
        self._check_data_consistency()
        
        # 计算综合评分
        overall_score = self._calculate_overall_score()
        overall_level = self._score_to_level(overall_score)
        
        report = DataQualityReport(
            check_time=datetime.now(),
            overall_level=overall_level,
            overall_score=overall_score,
            issues=self.issues,
            details=self.details
        )
        
        logger.info(f"数据质量检查完成: {overall_level.value} ({overall_score:.1f}分)")
        return report
    
    def _check_table_integrity(self):
        """检查表结构完整性"""
        try:
            from core.database import get_conn
            
            conn = get_conn()
            cursor = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
            existing_tables = {row[0] for row in cursor.fetchall()}
            
            for table_name, config in self.DATA_TABLES.items():
                if table_name not in existing_tables:
                    self.issues.append({
                        'type': 'table_missing',
                        'table': table_name,
                        'severity': 'critical',
                        'message': f"数据表缺失: {config['name']}"
                    })
                    self.details[table_name] = {'exists': False}
                else:
                    # 检查字段
                    cursor = conn.execute(f"PRAGMA table_info({table_name})")
                    existing_fields = {row[1] for row in cursor.fetchall()}
                    required_fields = set(config['required_fields'])
                    missing_fields = required_fields - existing_fields
                    
                    if missing_fields:
                        self.issues.append({
                            'type': 'fields_missing',
                            'table': table_name,
                            'severity': 'warning',
                            'message': f"{config['name']} 缺少字段: {missing_fields}"
                        })
                    
                    self.details[table_name] = {
                        'exists': True,
                        'field_count': len(existing_fields),
                        'missing_fields': list(missing_fields)
                    }
            
        except Exception as e:
            logger.error(f"检查表结构失败: {e}")
            self.issues.append({
                'type': 'check_error',
                'severity': 'critical',
                'message': f"表结构检查失败: {e}"
            })
    
    def _check_data_freshness(self):
        """检查数据新鲜度"""
        try:
            from core.database import get_conn
            
            conn = get_conn()
            now = datetime.now()
            
            for table_name, config in self.DATA_TABLES.items():
                if config['max_delay_hours'] is None:
                    continue  # 手动更新表不检查
                
                # 获取最新数据时间
                date_field = self._get_date_field(table_name)
                if not date_field:
                    continue
                
                try:
                    cursor = conn.execute(
                        f"SELECT MAX({date_field}) FROM {table_name}"
                    )
                    latest = cursor.fetchone()[0]
                    
                    if latest:
                        if isinstance(latest, str):
                            latest_dt = datetime.strptime(latest[:10], '%Y%m%d')
                        else:
                            latest_dt = latest
                        
                        delay_hours = (now - latest_dt).total_seconds() / 3600
                        max_delay = config['max_delay_hours']
                        
                        if delay_hours > max_delay * 2:
                            severity = 'critical'
                        elif delay_hours > max_delay:
                            severity = 'warning'
                        else:
                            severity = None
                        
                        if severity:
                            self.issues.append({
                                'type': 'data_stale',
                                'table': table_name,
                                'severity': severity,
                                'message': f"{config['name']} 数据延迟: {delay_hours:.1f}小时"
                            })
                        
                        if table_name in self.details:
                            self.details[table_name]['latest_data'] = str(latest)
                            self.details[table_name]['delay_hours'] = delay_hours
                    else:
                        self.issues.append({
                            'type': 'no_data',
                            'table': table_name,
                            'severity': 'warning',
                            'message': f"{config['name']} 无数据"
                        })
                        
                except Exception as e:
                    logger.warning(f"检查 {table_name} 新鲜度失败: {e}")
            
            conn.close()
            
        except Exception as e:
            logger.error(f"检查数据新鲜度失败: {e}")
    
    def _check_data_completeness(self):
        """检查数据完整性"""
        try:
            from core.database import get_conn
            
            conn = get_conn()
            
            # 检查关键表的记录数
            critical_tables = ['cache_daily', 'cache_moneyflow', 'news_records']
            
            for table_name in critical_tables:
                try:
                    cursor = conn.execute(f"SELECT COUNT(*) FROM {table_name}")
                    count = cursor.fetchone()[0]
                    
                    if table_name in self.details:
                        self.details[table_name]['record_count'] = count
                    
                    # 检查是否有空值
                    cursor = conn.execute(f"PRAGMA table_info({table_name})")
                    fields = [row[1] for row in cursor.fetchall()]
                    
                    null_issues = []
                    for field in fields[:5]:  # 只检查前5个字段
                        try:
                            cursor = conn.execute(
                                f"SELECT COUNT(*) FROM {table_name} WHERE {field} IS NULL"
                            )
                            null_count = cursor.fetchone()[0]
                            if null_count > 0:
                                null_issues.append(f"{field}:{null_count}")
                        except:
                            pass
                    
                    if null_issues:
                        self.issues.append({
                            'type': 'null_values',
                            'table': table_name,
                            'severity': 'warning',
                            'message': f"{table_name} 空值: {', '.join(null_issues)}"
                        })
                        
                except Exception as e:
                    logger.warning(f"检查 {table_name} 完整性失败: {e}")
            
            conn.close()
            
        except Exception as e:
            logger.error(f"检查数据完整性失败: {e}")
    
    def _check_data_consistency(self):
        """检查数据一致性"""
        try:
            # 检查持仓和监控池的股票代码是否有效
            try:
                from core.l2_pg import fetchall
                holding_codes = {
                    row[0] for row in fetchall(
                        "SELECT DISTINCT code FROM holdings"
                    )
                }
                watchlist_codes = {
                    row[0] for row in fetchall(
                        "SELECT code FROM watchlist"
                    )
                }
                
                # 检查是否有重复
                duplicates = holding_codes & watchlist_codes
                if duplicates:
                    self.issues.append({
                        'type': 'duplicate_codes',
                        'severity': 'warning',
                        'message': f"持仓和监控池重复: {duplicates}"
                    })
                
                self.details['code_consistency'] = {
                    'holdings_count': len(holding_codes),
                    'watchlist_count': len(watchlist_codes),
                    'duplicates': list(duplicates)
                }
                
            except Exception as e:
                logger.warning(f"检查代码一致性失败: {e}")
            
            conn.close()
            
        except Exception as e:
            logger.error(f"检查数据一致性失败: {e}")
    
    def _get_date_field(self, table_name: str) -> Optional[str]:
        """获取表的时间字段"""
        field_map = {
            'cache_daily': 'trade_date',
            'cache_moneyflow': 'trade_date',
            'cache_daily_basic': 'trade_date',
            'news_records': 'publish_time',
            'holdings': 'updated_at',
            'watchlist': 'updated_at'
        }
        return field_map.get(table_name)
    
    def _calculate_overall_score(self) -> float:
        """计算综合质量评分"""
        if not self.issues:
            return 100.0
        
        # 根据问题严重程度扣分
        deductions = {
            'critical': 20,
            'warning': 5
        }
        
        total_deduction = sum(
            deductions.get(issue['severity'], 0)
            for issue in self.issues
        )
        
        return max(0, 100 - total_deduction)
    
    def _score_to_level(self, score: float) -> DataQualityLevel:
        """分数转等级"""
        if score >= 90:
            return DataQualityLevel.EXCELLENT
        elif score >= 75:
            return DataQualityLevel.GOOD
        elif score >= 60:
            return DataQualityLevel.WARNING
        return DataQualityLevel.CRITICAL
    
    def generate_report_text(self) -> str:
        """生成文本报告"""
        if not self.details:
            return "暂无数据质量检查结果"
        
        lines = [
            "=" * 60,
            "数据质量检查报告",
            "=" * 60,
            f"检查时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"综合评分: {self._calculate_overall_score():.1f}/100",
            f"质量等级: {self._score_to_level(self._calculate_overall_score()).value}",
            "",
            f"发现问题: {len(self.issues)} 个",
            "-" * 60
        ]
        
        for issue in self.issues:
            icon = "🔴" if issue['severity'] == 'critical' else "⚠️"
            lines.append(f"{icon} [{issue['type']}] {issue['message']}")
        
        lines.extend([
            "",
            "=" * 60,
            "数据表状态",
            "=" * 60
        ])
        
        for table_name, detail in self.details.items():
            if isinstance(detail, dict) and 'exists' in detail:
                icon = "✅" if detail['exists'] else "❌"
                record_count = detail.get('record_count', 'N/A')
                lines.append(f"{icon} {table_name}: {record_count} 条记录")
        
        lines.append("=" * 60)
        return "\n".join(lines)


# 便捷函数
def check_data_quality() -> Dict:
    """
    快速检查数据质量
    
    Returns:
        质量检查结果
    """
    monitor = DataQualityMonitor()
    report = monitor.run_full_check()
    return report.to_dict()


def check_critical_data() -> Tuple[bool, List[str]]:
    """
    检查关键数据是否可用
    
    Returns:
        (是否可用, 问题列表)
    """
    monitor = DataQualityMonitor()
    report = monitor.run_full_check()
    
    critical_issues = [
        issue for issue in report.issues
        if issue['severity'] == 'critical'
    ]
    
    is_healthy = len(critical_issues) == 0 and report.overall_score >= 60
    
    messages = [issue['message'] for issue in critical_issues]
    
    return is_healthy, messages


def get_table_status(table_name: str) -> Dict:
    """
    获取指定表的状态
    
    Args:
        table_name: 表名
        
    Returns:
        表状态
    """
    try:
        from core.database import get_conn
        
        conn = get_conn()
        
        # 检查表是否存在
        cursor = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,)
        )
        exists = cursor.fetchone() is not None
        
        if not exists:
            return {'exists': False, 'error': '表不存在'}
        
        # 获取记录数
        cursor = conn.execute(f"SELECT COUNT(*) FROM {table_name}")
        count = cursor.fetchone()[0]
        
        # 获取最新数据时间
        date_field = DataQualityMonitor()._get_date_field(table_name)
        latest = None
        if date_field:
            try:
                cursor = conn.execute(f"SELECT MAX({date_field}) FROM {table_name}")
                latest = cursor.fetchone()[0]
            except:
                pass
        
        conn.close()
        
        return {
            'exists': True,
            'record_count': count,
            'latest_data': str(latest) if latest else None
        }
        
    except Exception as e:
        return {'exists': False, 'error': str(e)}
