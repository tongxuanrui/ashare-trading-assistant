# -*- coding: utf-8 -*-
"""Structure existing news rows into deduplicated shadow research events.

Only explicit codes/sectors already present in the source row (or literal
six-digit codes in text) are linked.  No event alters a v5.2/v6.2 score.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from core.pool_registry import bare_code, is_allowed_mainboard


DEFAULT_DB = "./data/openclaw.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS news_events(
  event_id TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  summary TEXT,
  first_publish_at TEXT,
  last_publish_at TEXT,
  category TEXT,
  sentiment TEXT,
  source_count INTEGER NOT NULL DEFAULT 1,
  confidence_state TEXT NOT NULL DEFAULT 'source_only',
  shadow_only INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS news_event_sources(
  event_id TEXT NOT NULL,
  news_record_id INTEGER NOT NULL UNIQUE,
  source TEXT,
  url TEXT,
  publish_at TEXT,
  PRIMARY KEY(event_id,news_record_id)
);
CREATE TABLE IF NOT EXISTS news_event_links(
  event_id TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  link_basis TEXT NOT NULL,
  PRIMARY KEY(event_id,entity_type,entity_id)
);
CREATE TABLE IF NOT EXISTS news_event_outcomes(
  event_id TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  horizon TEXT NOT NULL,
  return_pct REAL,
  excess_return REAL,
  result_date TEXT,
  filled_at TEXT,
  PRIMARY KEY(event_id,entity_id,horizon)
);
"""


def connect(path: str = DEFAULT_DB) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def _normalize_title(title: str) -> str:
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", str(title or "")).lower()


def _json_list(value) -> list[str]:
    if value is None:
        return []
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    except (ValueError, TypeError):
        pass
    return []


def structure_pending(limit: int = 2000, db_path: str = DEFAULT_DB) -> dict:
    if str(db_path).replace("\\", "/").lower() == DEFAULT_DB.lower():
        return _structure_pending_pg(limit=limit)
    with connect(db_path) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(news_records)")}
        if not columns:
            return {"examined": 0, "events": 0, "sources": 0, "links": 0, "status": "news_records_missing"}
        wanted = [
            name for name in (
                "id", "source", "title", "content", "url", "publish_time", "crawl_time",
                "category", "sentiment", "related_stocks", "related_sectors",
            ) if name in columns
        ]
        rows = db.execute(
            f"""SELECT {','.join('n.'+name for name in wanted)} FROM news_records n
                LEFT JOIN news_event_sources s ON s.news_record_id=n.id
                WHERE s.news_record_id IS NULL ORDER BY n.id LIMIT ?""",
            (int(limit),),
        ).fetchall()
        stats = {"examined": len(rows), "events": 0, "sources": 0, "links": 0, "status": "success"}
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        for row in rows:
            item = dict(row)
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            publish = str(item.get("publish_time") or item.get("crawl_time") or now)
            # Date bucket prevents unrelated recurring headlines months apart
            # from being merged, while exact same-day reprints deduplicate.
            fingerprint = hashlib.sha256(
                f"{_normalize_title(title)}|{publish[:10]}".encode("utf-8")
            ).hexdigest()
            event_id = "news_" + fingerprint[:24]
            existed = db.execute("SELECT 1 FROM news_events WHERE event_id=?", (event_id,)).fetchone()
            db.execute(
                """INSERT INTO news_events(
                     event_id,fingerprint,title,summary,first_publish_at,last_publish_at,
                     category,sentiment,source_count,confidence_state,shadow_only,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,1,'source_only',1,?,?)
                   ON CONFLICT(event_id) DO UPDATE SET
                     first_publish_at=MIN(first_publish_at,excluded.first_publish_at),
                     last_publish_at=MAX(last_publish_at,excluded.last_publish_at),
                     source_count=source_count+1,updated_at=excluded.updated_at""",
                (
                    event_id, fingerprint, title, str(item.get("content") or "")[:1000],
                    publish, publish, item.get("category"), item.get("sentiment"), now, now,
                ),
            )
            db.execute(
                "INSERT OR IGNORE INTO news_event_sources(event_id,news_record_id,source,url,publish_at) VALUES(?,?,?,?,?)",
                (event_id, item["id"], item.get("source"), item.get("url"), publish),
            )
            stats["events"] += int(not existed)
            stats["sources"] += 1
            explicit_codes = set(_json_list(item.get("related_stocks")))
            literal_codes = set(re.findall(r"(?<!\d)(?:600|601|603|605|000|001|002|003)\d{3}(?!\d)", title + " " + str(item.get("content") or "")))
            for raw in sorted(explicit_codes | literal_codes):
                code = bare_code(raw)
                if not is_allowed_mainboard(code):
                    continue
                basis = "source_related_stocks" if raw in explicit_codes else "literal_code"
                stats["links"] += db.execute(
                    "INSERT OR IGNORE INTO news_event_links(event_id,entity_type,entity_id,link_basis) VALUES(?,'stock',?,?)",
                    (event_id, code, basis),
                ).rowcount
            for sector in sorted(set(_json_list(item.get("related_sectors")))):
                if sector.strip():
                    stats["links"] += db.execute(
                        "INSERT OR IGNORE INTO news_event_links(event_id,entity_type,entity_id,link_basis) VALUES(?,'sector',?,'source_related_sectors')",
                        (event_id, sector.strip()),
                    ).rowcount
        db.commit()
        return stats


def _structure_pending_pg(limit: int = 2000) -> dict:
    from psycopg2.extras import RealDictCursor
    from core.research_pg import ensure_schema, transaction

    ensure_schema()
    with transaction() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema=current_schema() AND table_name='news_records'"
            )
            columns = {row["column_name"] for row in cur.fetchall()}
            if not columns:
                return {"examined": 0, "events": 0, "sources": 0, "links": 0, "status": "news_records_missing"}
            wanted = [
                name for name in ("id", "source", "title", "content", "url", "category", "sentiment", "related_stocks", "related_sectors")
                if name in columns
            ]
            select_items = ["n." + name for name in wanted]
            if "publish_time" in columns:
                select_items.append("n.publish_time")
            elif "published_at" in columns:
                select_items.append("n.published_at AS publish_time")
            if "crawl_time" in columns:
                select_items.append("n.crawl_time")
            elif "created_at" in columns:
                select_items.append("n.created_at AS crawl_time")
            if "related_stocks" not in columns and "pool_stocks" in columns:
                select_items.append("n.pool_stocks AS related_stocks")
            cur.execute(
                f"""SELECT {','.join(select_items)} FROM news_records n
                    LEFT JOIN news_event_sources s ON s.news_record_id=n.id
                    WHERE s.news_record_id IS NULL ORDER BY n.id LIMIT %s""",
                (int(limit),),
            )
            rows = cur.fetchall()
            stats = {"examined": len(rows), "events": 0, "sources": 0, "links": 0, "status": "success"}
            now = datetime.now().astimezone().isoformat(timespec="seconds")
            for row in rows:
                item = dict(row)
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                publish = str(item.get("publish_time") or item.get("crawl_time") or now)
                fingerprint = hashlib.sha256(
                    f"{_normalize_title(title)}|{publish[:10]}".encode("utf-8")
                ).hexdigest()
                event_id = "news_" + fingerprint[:24]
                cur.execute("SELECT 1 FROM news_events WHERE event_id=%s", (event_id,))
                existed = cur.fetchone()
                cur.execute(
                    """INSERT INTO news_events(
                         event_id,fingerprint,title,summary,first_publish_at,last_publish_at,
                         category,sentiment,source_count,confidence_state,shadow_only,created_at,updated_at)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,1,'source_only',1,%s,%s)
                       ON CONFLICT(event_id) DO UPDATE SET
                         first_publish_at=LEAST(news_events.first_publish_at,EXCLUDED.first_publish_at),
                         last_publish_at=GREATEST(news_events.last_publish_at,EXCLUDED.last_publish_at),
                         source_count=news_events.source_count+1,updated_at=EXCLUDED.updated_at""",
                    (event_id, fingerprint, title, str(item.get("content") or "")[:1000],
                     publish, publish, item.get("category"), item.get("sentiment"), now, now),
                )
                cur.execute(
                    """INSERT INTO news_event_sources(event_id,news_record_id,source,url,publish_at)
                       VALUES(%s,%s,%s,%s,%s) ON CONFLICT(news_record_id) DO NOTHING""",
                    (event_id, item["id"], item.get("source"), item.get("url"), publish),
                )
                stats["events"] += int(not existed)
                stats["sources"] += 1
                explicit_codes = set(_json_list(item.get("related_stocks")))
                literal_codes = set(re.findall(
                    r"(?<!\d)(?:600|601|603|605|000|001|002|003)\d{3}(?!\d)",
                    title + " " + str(item.get("content") or ""),
                ))
                for raw in sorted(explicit_codes | literal_codes):
                    code = bare_code(raw)
                    if not is_allowed_mainboard(code):
                        continue
                    basis = "source_related_stocks" if raw in explicit_codes else "literal_code"
                    cur.execute(
                        """INSERT INTO news_event_links(event_id,entity_type,entity_id,link_basis)
                           VALUES(%s,'stock',%s,%s)
                           ON CONFLICT(event_id,entity_type,entity_id) DO NOTHING""",
                        (event_id, code, basis),
                    )
                    stats["links"] += cur.rowcount
                for sector in sorted(set(_json_list(item.get("related_sectors")))):
                    if sector.strip():
                        cur.execute(
                            """INSERT INTO news_event_links(event_id,entity_type,entity_id,link_basis)
                               VALUES(%s,'sector',%s,'source_related_sectors')
                               ON CONFLICT(event_id,entity_type,entity_id) DO NOTHING""",
                            (event_id, sector.strip()),
                        )
                        stats["links"] += cur.rowcount
            return stats
