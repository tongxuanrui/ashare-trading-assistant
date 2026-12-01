"""Production L2 health check against PG and the service health snapshot."""
import json
from pathlib import Path

from core.l2_pg import fetchall
from core.mqtt_config import get_subscription_snapshot

HEALTH_PATH = Path("./logs/l2_nats_health.json")


def check_l2_health() -> dict:
    snapshot = get_subscription_snapshot()
    rows = fetchall(
        """
        SELECT p.code,
               count(t.*) AS trans_count,
               max(t.trade_time) AS last_trade_time
        FROM unnest(%s::text[]) WITH ORDINALITY AS p(code,position)
        LEFT JOIN l2_trans t
          ON t.code=p.code AND t.trade_date=CURRENT_DATE
        GROUP BY p.position,p.code
        ORDER BY p.position
        """,
        (list(snapshot.stocks),),
    )
    covered = sum(1 for _, count, _ in rows if count)
    health = {}
    if HEALTH_PATH.exists():
        health = json.loads(HEALTH_PATH.read_text(encoding="utf-8"))
    return {
        "pool_count": len(snapshot.stocks),
        "pool_revision": snapshot.revision,
        "trans_coverage": covered,
        "missing": [code for code, count, _ in rows if not count],
        "service": health,
    }


if __name__ == "__main__":
    result = check_l2_health()
    print(
        f"pool={result['pool_count']} "
        f"trans_coverage={result['trans_coverage']} "
        f"service={result['service'].get('status','UNKNOWN')}"
    )
    if result["missing"]:
        print("missing:", ",".join(result["missing"]))
