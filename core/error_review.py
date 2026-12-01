import sys


#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
错误复盘系统 - 自动读取 error_log 并生成改进建议
"""

import sqlite3
from datetime import datetime, timedelta


def get_recent_errors(days=7, limit=10):
    """获取近期错误记录"""
    from core.database import DB_PATH
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    start_date = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')
    
    cursor.execute("""
        SELECT * FROM error_log 
        WHERE date >= ? 
        ORDER BY date DESC, id DESC
        LIMIT ?
    """, (start_date, limit))
    
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def analyze_errors(errors):
    """分析错误模式"""
    if not errors:
        return "近期无错误记录，继续保持！"
    
    # 统计错误类型
    error_types = {}
    for e in errors:
        err_type = e.get('error_type', 'unknown')
        error_types[err_type] = error_types.get(err_type, 0) + 1
    
    # 生成建议
    suggestions = []
    
    if 'data_fetch' in error_types:
        suggestions.append("数据获取错误较多，建议检查网络或接口权限")
    
    if 'analysis' in error_types:
        suggestions.append("分析逻辑有错误，需要review相关代码")
    
    if 'recommendation' in error_types:
        suggestions.append("建议生成有误，需检查约束条件")
    
    # 默认建议
    if not suggestions:
        suggestions.append("建议定期review错误日志，持续改进")
    
    return '\n'.join(suggestions)


def format_error_review(days=7):
    """格式化错误复盘报告"""
    errors = get_recent_errors(days)
    
    lines = []
    lines.append('\n[错误复盘]')
    lines.append('-' * 40)
    lines.append(f'近{days}天错误数: {len(errors)}')
    
    if errors:
        lines.append('\n最近3条:')
        for e in errors[:3]:
            lines.append(f"  {e['date']} {e['context']}: {e['error_message'][:30]}...")
        
        lines.append('\n改进建议:')
        lines.append(analyze_errors(errors))
    else:
        lines.append('无错误记录，继续保持！')
    
    return '\n'.join(lines)


# 测试
if __name__ == '__main__':
    print(format_error_review())
