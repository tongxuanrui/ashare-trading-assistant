import json
import sqlite3

from core.news_event_store import structure_pending
from core.shadow_research import build_shadow_report
from core.signal_event_store import connect


def test_news_deduplicates_sources_and_links_only_allowed_codes(tmp_path):
    path = str(tmp_path / "x.db")
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE news_records(
      id INTEGER PRIMARY KEY,source TEXT,title TEXT,content TEXT,url TEXT,
      publish_time TEXT,crawl_time TEXT,category TEXT,sentiment TEXT,
      related_stocks TEXT,related_sectors TEXT)""")
    for source in ("a", "b"):
        db.execute("INSERT INTO news_records(source,title,content,publish_time,related_stocks,related_sectors) VALUES(?,?,?,?,?,?)",
                   (source, "600001重大事项", "同一事件", "2026-07-14 10:00:00", json.dumps(["600001", "300001"]), json.dumps(["测试板块"])))
    db.commit(); db.close()
    stats = structure_pending(db_path=path)
    assert stats["events"] == 1 and stats["sources"] == 2
    with sqlite3.connect(path) as db:
        codes = [row[0] for row in db.execute("SELECT entity_id FROM news_event_links WHERE entity_type='stock'")]
        assert codes == ["600001"]


def test_shadow_report_never_authorizes_production(tmp_path):
    path = str(tmp_path / "x.db"); output = str(tmp_path / "report.json")
    with connect(path) as db:
        db.commit()
    report = build_shadow_report(path, output, min_samples=30)
    assert report["shadow_only"]
    assert report["production_change_authorized"] is False
    assert report["groups"]["all"]["eligible_for_review"] is False

