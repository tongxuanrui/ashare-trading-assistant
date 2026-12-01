"""Current 100-stock L2 coverage check against PostgreSQL/TimescaleDB."""
from datetime import date, datetime
import json

from core.l2_pg import fetchall
from core.mqtt_config import get_subscription_snapshot


def check_daily_coverage(trade_date: str = None) -> dict:
    target = trade_date or date.today().isoformat()
    snapshot = get_subscription_snapshot()
    codes = list(snapshot.stocks)
    trans = dict(
        fetchall(
            """
            SELECT code,count(*) FROM l2_trans
            WHERE trade_date=%s AND code=ANY(%s)
            GROUP BY code
            """,
            (target, codes),
        )
    )
    orders = dict(
        fetchall(
            """
            SELECT code,count(*) FROM l2_order
            WHERE trade_date=%s AND code=ANY(%s)
            GROUP BY code
            """,
            (target, codes),
        )
    )
    any_covered = {code for code in codes if trans.get(code) or orders.get(code)}
    complete = {code for code in codes if trans.get(code) and orders.get(code)}
    return {
        "date": target,
        "pool_revision": snapshot.revision,
        "total": len(codes),
        "trans_covered": len(trans),
        "order_covered": len(orders),
        "any_covered": len(any_covered),
        "complete_covered": len(complete),
        "coverage": round(len(any_covered) * 100 / max(len(codes), 1)),
        "missing": [code for code in codes if code not in any_covered],
        "trans_missing": [code for code in codes if code not in trans],
        "order_missing": [code for code in codes if code not in orders],
        "trans_rows": sum(trans.values()),
        "order_rows": sum(orders.values()),
    }


def run_coverage_check(trade_date: str = None, notify: bool = True) -> dict:
    result = check_daily_coverage(trade_date)
    result["gaps"] = len(result["missing"])
    if notify:
        try:
            from core.config_center import WEBHOOK
            from core.notification_gateway import enqueue_webhook

            content = (
                f"**L2覆盖 {result['date']}**\n"
                f"成交: {result['trans_covered']}/{result['total']} "
                f"委托: {result['order_covered']}/{result['total']} "
                f"任一流: {result['any_covered']}/{result['total']}\n"
                f"缺失: {', '.join(result['missing'][:20]) or '无'}"
            )
            enqueue_webhook(
                WEBHOOK,
                json={
                    "msg_type": "interactive",
                    "card": {
                        "header": {
                            "title": {
                                "tag": "plain_text",
                                "content": f"L2覆盖 {result['any_covered']}/{result['total']}",
                            },
                            "template": "green"
                            if not result["missing"]
                            else "red",
                        },
                        "elements": [
                            {
                                "tag": "div",
                                "text": {"tag": "lark_md", "content": content},
                            }
                        ],
                    },
                },
                source=__name__,
            )
        except Exception:
            # A monitoring notification failure must not change coverage truth.
            pass
    return result


if __name__ == "__main__":
    print(json.dumps(run_coverage_check(notify=False), ensure_ascii=False, indent=2))
