# -*- coding: utf-8 -*-
"""
全链路日志模块 v1.0
conversation_log: 每次对话+上下文+触发分析ID
analysis_log:   v5.2选股+timing择时+板块扫描 全量记录
decision_log:   每次买卖操作+事后盈亏验证
version_log:    每个版本变更+原因
"""
import sqlite3, json
from datetime import datetime

DB_PATH = './data/openclaw.db'


def init_all_tables():
    """初始化全部日志表"""
    db = sqlite3.connect(DB_PATH)
    
    tables = {
        'conversation_log': """
            CREATE TABLE IF NOT EXISTS conversation_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                question TEXT NOT NULL,
                context TEXT,
                analysis_ran INTEGER DEFAULT 0,
                analysis_id INTEGER,
                decision_id INTEGER,
                answer_summary TEXT,
                result_correct INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now','localtime'))
            )
        """,
        'analysis_log': """
            CREATE TABLE IF NOT EXISTS analysis_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                analysis_type TEXT NOT NULL,
                stock_code TEXT,
                stock_name TEXT,
                input_data TEXT,
                scoring_detail TEXT,
                l2_data TEXT,
                reasoning TEXT,
                conclusion TEXT,
                confidence INTEGER,
                hermes_result TEXT,
                final_decision TEXT,
                result_1d REAL,
                lessons TEXT,
                created_at TEXT DEFAULT (datetime('now','localtime'))
            )
        """,
        'decision_log': """
            CREATE TABLE IF NOT EXISTS decision_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                stock_code TEXT,
                stock_name TEXT,
                decision TEXT NOT NULL,
                price REAL,
                quantity INTEGER,
                reason TEXT,
                indicators TEXT,
                result_pnl REAL,
                correct INTEGER DEFAULT 0,
                review TEXT,
                created_at TEXT DEFAULT (datetime('now','localtime'))
            )
        """,
        'version_log': """
            CREATE TABLE IF NOT EXISTS version_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                module TEXT NOT NULL,
                version TEXT NOT NULL,
                change_type TEXT NOT NULL,
                title TEXT NOT NULL,
                reason TEXT NOT NULL,
                before TEXT,
                after TEXT,
                related_p0 TEXT,
                created_at TEXT DEFAULT (datetime('now','localtime'))
            )
        """,
    }
    
    for name, sql in tables.items():
        try:
            db.execute(sql)
        except Exception as e:
            print(f"WARN: {name} {e}")
    
    db.commit()
    db.close()
    return True


def log_conversation(question: str, context: str = '', analysis_ran: int = 0,
                     analysis_id: int = None, answer_summary: str = ''):
    """每次对话自动记录"""
    db = sqlite3.connect(DB_PATH, timeout=5)
    cur = db.execute("""
        INSERT INTO conversation_log (ts, question, context, analysis_ran, analysis_id, answer_summary)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (datetime.now().isoformat(), question, context, analysis_ran, analysis_id, answer_summary))
    conv_id = cur.lastrowid
    db.commit()
    db.close()
    return conv_id


def log_analysis(analysis_type: str, stock_code: str, stock_name: str,
                 input_data: dict, scoring_detail: dict, l2_data: dict,
                 reasoning: str, conclusion: str, confidence: int,
                 hermes_result: str = None, final_decision: str = None) -> int:
    """通用分析日志"""
    db = sqlite3.connect(DB_PATH, timeout=5)
    cur = db.execute("""
        INSERT INTO analysis_log (ts, analysis_type, stock_code, stock_name,
            input_data, scoring_detail, l2_data, reasoning, conclusion, 
            confidence, hermes_result, final_decision)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (datetime.now().isoformat(), analysis_type, stock_code, stock_name,
          json.dumps(input_data, ensure_ascii=False),
          json.dumps(scoring_detail, ensure_ascii=False),
          json.dumps(l2_data, ensure_ascii=False),
          reasoning, conclusion, confidence, hermes_result, final_decision))
    aid = cur.lastrowid
    db.commit()
    db.close()
    return aid


def log_decision(stock_code: str, stock_name: str, decision: str,
                 price: float, quantity: int, reason: str, indicators: dict) -> int:
    """买卖决策日志"""
    db = sqlite3.connect(DB_PATH, timeout=5)
    cur = db.execute("""
        INSERT INTO decision_log (ts, stock_code, stock_name, decision, price, 
            quantity, reason, indicators)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (datetime.now().isoformat(), stock_code, stock_name, decision,
          price, quantity, reason, json.dumps(indicators, ensure_ascii=False)))
    did = cur.lastrowid
    db.commit()
    db.close()
    return did


def log_version_change(module: str, version: str, change_type: str, 
                       title: str, reason: str, before: str, after: str, 
                       related_p0: str = None):
    """版本变更日志"""
    db = sqlite3.connect(DB_PATH, timeout=5)
    db.execute("""
        INSERT INTO version_log (ts, module, version, change_type, title, reason, before, after, related_p0)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (datetime.now().isoformat(), module, version, change_type, title, reason, before, after, related_p0))
    db.commit()
    db.close()


def link_conv_to_analysis(conv_id: int, analysis_id: int):
    """关联对话和分析"""
    db = sqlite3.connect(DB_PATH, timeout=5)
    db.execute("UPDATE conversation_log SET analysis_id=?, analysis_ran=1 WHERE id=?", 
               (analysis_id, conv_id))
    db.commit()
    db.close()


# 初始化
init_all_tables()
