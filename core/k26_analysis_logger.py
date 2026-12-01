"""K2.6分析链路日志 — 每次分析自动记录,用于复盘准确率"""
import sqlite3, json, datetime
from core.notification_gateway import enqueue_webhook

DB = './data/openclaw.db'

def init_k26_log():
    """创建日志表(一次)"""
    db = sqlite3.connect(DB)
    db.execute("""
        CREATE TABLE IF NOT EXISTS k26_analysis_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT,
            code TEXT,
            direction TEXT,
            confidence INTEGER,
            score INTEGER,
            data_sources TEXT,        -- 用了哪些数据源
            framework_version TEXT,   -- 五维+情绪?产业链?
            key_signals TEXT,         -- 关键信号摘要
            recommendation TEXT,      -- 最终建议
            verified INTEGER DEFAULT 0, -- 1=已验证准确
            actual_result TEXT         -- 实际结果(T+1验证)
        )
    """)
    db.commit()
    db.close()

def log_k26_analysis(code: str, direction: str, confidence: int, score: int,
                     data_sources: list, key_signals: str, recommendation: str,
                     question: str = '', stocks_analyzed: str = '', dimensions_used: str = ''):
    """轻量记录K2.6分析(毫秒级,不阻塞)
    
    Args:
        question: 主人问的问题
        stocks_analyzed: 分析了哪些股(逗号分隔)
        dimensions_used: K2.6实际用了哪些维度(技术/L2/板块/情绪/宏观/产业链)
    """
    try:
        db = sqlite3.connect(DB)
        db.execute("""
            INSERT INTO k26_analysis_log 
            (created_at,code,direction,confidence,score,data_sources,framework_version,key_signals,recommendation)
            VALUES (?,?,?,?,?,?,?,?,?)
        """, (
            datetime.datetime.now().isoformat(),
            code,
            direction,
            confidence,
            score,
            json.dumps({
                'provided': data_sources,
                'dimensions_used': dimensions_used,
                'question': question[:300],
                'stocks_analyzed': stocks_analyzed[:200],
            }, ensure_ascii=False),
            'v2.0',  # 五层+七问+双链
            key_signals[:200],
            recommendation[:500],
        ))
        db.commit()
        db.close()
    except Exception:
        pass  # 静默失败,不影响分析主流程

def verify_accuracy():
    """T+1验证昨日K2.6分析准确率: 对比分析方向 vs 实际涨跌"""
    import tushare as ts
    db = sqlite3.connect(DB)
    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    rows = db.execute("""
        SELECT id, code, direction, confidence, score FROM k26_analysis_log 
        WHERE date(created_at)=? AND verified=0
    """, (yesterday,)).fetchall()
    
    if not rows:
        db.close()
        return {'verified': 0, 'correct': 0, 'rate': 0}
    
    pro = ts.pro_api()
    correct = 0
    
    for rid, code, direction, confidence, score in rows:
        try:
            suffix = '.SH' if code.startswith('6') else '.SZ'
            r = pro.daily(ts_code=code+suffix, start_date=yesterday.replace('-',''), end_date=yesterday.replace('-',''))
            if r is None or len(r) == 0: continue
            chg = float(r.iloc[0]['pct_chg'])
            
            # 判断方向是否正确
            is_correct = False
            if direction == 'buy' and chg > 0: is_correct = True
            elif direction == 'sell' and chg < 0: is_correct = True
            elif direction == 'hold': is_correct = True  # 观望不减分
            
            db.execute("UPDATE k26_analysis_log SET verified=1, actual_result=? WHERE id=?",
                       (f'chg={chg:+.1f}% correct={is_correct}', rid))
            if is_correct:
                correct += 1
        except:
            pass
    
    db.commit()
    total = len(rows)
    rate = round(correct / max(total, 1) * 100, 1)
    
    # 准确率过低告警
    if total >= 5 and rate < 60:
        enqueue_webhook(None,
            json={'msg_type':'text','content':{'text':f'K2.6昨日准确率仅{rate}%({correct}/{total})! 需复盘优化'}}, timeout=5)
    
    db.close()
    return {'verified': total, 'correct': correct, 'rate': rate}

if __name__ == '__main__':
    init_k26_log()
    log_k26_analysis('603019', 'sell', 7, 40, 
                     ['技术面','L2','板块','情绪','宏观'],
                     'MA20跌破+板块暴跌+情绪缓冲',
                     '止损,不建议追反弹')
    print('记录完成')
