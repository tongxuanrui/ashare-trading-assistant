# -*- coding: utf-8 -*-
"""Read-only broker receipt intake for the forward 珍宝岛 AB SHADOW loop.

This service never submits broker orders and never updates production holdings.
It imports broker-exported order/fill files, preserves their hashes/raw rows,
and links only unambiguous receipts to already-sent execution plans.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path

# The scheduled cycle also runs this file directly from outside the package.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Keep the legacy import surface, including the helpers used by account reconciliation.
from trade_review.receipts import (
    ALIASES, CN_TZ, FEE_FIELDS, FILLED_STATUSES, PARTIAL_STATUSES, TERMINAL_NO_FILL_STATUSES, Receipt, canonical_row,
    decimal_value, evaluate_sample, int_value, is_terminal_no_fill_status, normalize_code,
    normalize_side, parse_date, parse_datetime, parse_receipt,
)
from trade_review.review import read_csv

TARGET_SAMPLE_COUNT = 30


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_rows(path: Path) -> list[dict[str, object]]:
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise RuntimeError("openpyxl is required for Excel broker exports") from exc
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = book.active
            rows = sheet.iter_rows(values_only=True)
            header = [str(v or "").strip() for v in next(rows, ())]
            if not header or "" in header or len(set(header)) != len(header):
                raise ValueError(f"{path.name}: expected distinct, nonempty Excel headers")
            return [dict(zip(header, values)) for values in rows if any(v not in (None, "") for v in values)]
        finally:
            book.close()
    if suffix != ".csv":
        raise ValueError(f"unsupported receipt file: {path.name}")
    _, rows, _ = read_csv(path)
    return [row for _, row in rows]


def receipt_key(receipt: Receipt, broker: str, account_alias: str) -> str:
    external = receipt.trade_id if receipt.kind == "FILL" else receipt.order_id
    raw = f"{broker}|{account_alias}|{receipt.kind}|{receipt.trade_date}|{external}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_sent_plans(workspace: Path) -> list[dict]:
    root = workspace / "queue" / "notifications" / "sent"
    plans = []
    for path in sorted(root.glob("**/*.json")):
        try:
            raw = path.read_bytes()
            item = json.loads(raw.decode("utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if item.get("source") != "core_pool_opportunity_monitor":
            continue
        if item.get("event_type") != "entry_execution_plan" or item.get("outcome") != "sent":
            continue
        meta = item.get("metadata") or {}
        low, high = meta.get("entry_low"), meta.get("entry_high")
        if not meta.get("execution_ready") or low is None or high is None:
            continue
        sent_at = datetime.fromisoformat(str(item.get("finished_at") or item["created_at"]))
        plans.append({
            "plan_key": item["dedup_key"], "notification_id": item["id"],
            "plan_date": sent_at.date(), "code": normalize_code(meta["code"]), "sent_at": sent_at,
            "entry_low": Decimal(str(low)), "entry_high": Decimal(str(high)),
            "hard_stop": meta.get("hard_stop"), "first_target": meta.get("first_target"),
            "score": meta.get("score"), "candidate_rank": meta.get("candidate_rank"),
            "metadata": meta, "source_file": str(path),
            "source_sha256": hashlib.sha256(raw).hexdigest(),
        })
    unique = {p["plan_key"]: p for p in plans}
    return [unique[key] for key in sorted(unique)]


def install_schema(conn, schema_path: Path) -> None:
    with atomic(conn),conn.cursor() as cur:
        cur.execute(schema_path.read_text(encoding="utf-8"))


def sync_plans(conn, workspace: Path) -> int:
    count = 0
    with atomic(conn),conn.cursor() as cur:
        cur.execute("SELECT activated_at FROM ab_execution_loop_state WHERE singleton=1")
        activated_at = cur.fetchone()[0]
        for plan in load_sent_plans(workspace):
            cohort = "PROSPECTIVE" if plan["sent_at"] >= activated_at else "HISTORICAL_RECOVERY"
            cur.execute(
                "SELECT signal_date FROM ab_daily_candidates WHERE code=%s AND signal_date<%s ORDER BY signal_date DESC LIMIT 1",
                (plan["code"], plan["plan_date"]),
            )
            row = cur.fetchone()
            signal_date = row[0] if row else None
            cur.execute(
                """INSERT INTO ab_execution_plans(
                    plan_key,notification_id,cohort,signal_date,plan_date,code,sent_at,entry_low,entry_high,
                    hard_stop,first_target,score,candidate_rank,metadata,source_file,source_sha256)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)
                   ON CONFLICT(plan_key) DO NOTHING""",
                (plan["plan_key"], plan["notification_id"], cohort, signal_date, plan["plan_date"], plan["code"],
                 plan["sent_at"], plan["entry_low"], plan["entry_high"], plan["hard_stop"],
                 plan["first_target"], plan["score"], plan["candidate_rank"],
                 json.dumps(plan["metadata"], ensure_ascii=False), plan["source_file"], plan["source_sha256"]),
            )
            count += cur.rowcount
            cur.execute(
                "INSERT INTO ab_forward_samples(plan_key) VALUES(%s) ON CONFLICT(plan_key) DO NOTHING",
                (plan["plan_key"],),
            )
    return count


@contextmanager
def atomic(conn):
    """Works with the project's pooled autocommit connections as well as tests."""
    previous = conn.autocommit
    if previous:
        conn.autocommit = False
    try:
        yield
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if previous:
            conn.autocommit = True


def _rows(cur) -> list[dict]:
    names = [column[0] for column in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def _event(cur, key, digest, kind, old, new, reason=None):
    cur.execute(
        """INSERT INTO ab_broker_receipt_events
           (receipt_key,file_sha256,event_kind,old_row,new_row,reason)
           VALUES(%s,%s,%s,%s::jsonb,%s::jsonb,%s)""",
        (key,digest,kind,json.dumps(old,default=str) if old else None,
         json.dumps(new,ensure_ascii=False,default=str),reason),
    )


def _archived_fill(row: dict) -> Receipt:
    raw = row.get("raw_row")
    if not isinstance(raw, dict):
        raise ValueError("missing original fill")
    receipt = parse_receipt(raw)
    if receipt.kind != "FILL":
        raise ValueError("expected a fill")
    return receipt


def _fill_revision(old: dict, receipt: Receipt) -> str:
    """Do not lose archived evidence when a broker exports the same trade again."""
    try:
        prior = _archived_fill(old)
    except (ValueError, ArithmeticError):
        return "CONFLICT"
    missing = set(old["missing_fee_fields"] or [])
    if any(name not in missing and name not in receipt.missing_fee_fields
           and old[name] != getattr(receipt, name) for name in FEE_FIELDS):
        return "CONFLICT"
    before, after = prior.status.upper(), receipt.status.upper()
    complete_fees = receipt.fee_complete and not old["fee_complete"]
    update = False
    loses_evidence = bool(before and not after)
    for field in ("declared_order_qty", "declared_order_at", "exchange"):
        left, right = getattr(prior, field), getattr(receipt, field)
        if left is not None and right is not None and left != right:
            return "CONFLICT"
        if left is None and right is not None:
            update = True
        if left is not None and right is None:
            loses_evidence = True
    if after != before and after and not any(
        {before, after} <= group for group in (FILLED_STATUSES, PARTIAL_STATUSES)
    ):
        # A partial fill can be re-exported after the remaining shares execute.
        later = receipt.updated_at is not None and receipt.updated_at > (prior.updated_at or prior.occurred_at)
        added = not before and after in FILLED_STATUSES | PARTIAL_STATUSES
        completed = later and before in {"部成", "部分成交", "PARTIALLY_FILLED"} and after in FILLED_STATUSES
        if not (added or completed):
            return "CONFLICT"
        update = True
    if not complete_fees and not update:
        return "DUPLICATE"
    # The replacement row must retain the previous evidence, even for fee-only updates.
    if loses_evidence or not set(receipt.missing_fee_fields) <= missing:
        return "CONFLICT"
    return "FEE_COMPLETED" if complete_fees else "FILL_EVIDENCE_UPDATE"


def import_receipt_file(conn, path: Path, *, broker: str, account_alias: str) -> dict:
    digest = file_sha256(path)
    parsed = [parse_receipt(row) for row in read_rows(path)]
    conflicts = updates = duplicates = 0
    with atomic(conn), conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('ab_receipt_import'))")
        cur.execute("SELECT broker,account_alias,row_count FROM ab_broker_receipt_files WHERE file_sha256=%s", (digest,))
        existing = cur.fetchone()
        if existing:
            if existing[:2] != (broker,account_alias):
                raise ValueError("same file was imported for a different account; review provenance")
            return {"status": "already_imported", "rows": existing[2], "sha256": digest}
        cur.execute(
            """INSERT INTO ab_broker_receipt_files
               (file_sha256,source_file,broker,account_alias,row_count,import_status)
               VALUES(%s,%s,%s,%s,%s,'IMPORTED')""",
            (digest, str(path), broker, account_alias, len(parsed)),
        )
        for receipt in parsed:
            key = receipt_key(receipt, broker, account_alias)
            raw_json = json.dumps(receipt.raw, ensure_ascii=False)
            table = "ab_broker_orders" if receipt.kind == "ORDER" else "ab_broker_fills"
            cur.execute(f"SELECT * FROM {table} WHERE receipt_key=%s FOR UPDATE", (key,))
            prior = _rows(cur)
            if prior:
                old = prior[0]
                common_changed = old["code"] != receipt.code or old["side"] != receipt.side
                if receipt.kind == "ORDER":
                    changed = common_changed or old["order_qty"] != receipt.quantity or old["order_price"] != (receipt.price or None) or old["order_at"] != receipt.occurred_at
                    same = old["filled_qty"] == receipt.filled_qty and old["order_status"] == receipt.status
                    ordered = receipt.updated_at is not None and receipt.updated_at > (old["status_updated_at"] or old["order_at"])
                    monotone = receipt.filled_qty >= old["filled_qty"]
                    if is_terminal_no_fill_status(old["order_status"]):
                        monotone = monotone and same
                    if not changed and same:
                        _event(cur,key,digest,"DUPLICATE",old,receipt.raw)
                        duplicates += 1
                        continue
                    if not changed and ordered and monotone and not old["review_reason"]:
                        _event(cur,key,digest,"ORDER_STATUS_UPDATE",old,receipt.raw)
                        cur.execute("""UPDATE ab_broker_orders SET filled_qty=%s,order_status=%s,
                          status_updated_at=%s,raw_row=%s::jsonb,file_sha256=%s WHERE receipt_key=%s""",
                          (receipt.filled_qty,receipt.status,receipt.updated_at,raw_json,digest,key))
                        updates += 1
                        continue
                    reason = "ORDER_REVISION_UNORDERED_OR_CONFLICTING"
                else:
                    changed = common_changed or any(old[name] != value for name,value in {
                        "fill_qty":receipt.quantity,"fill_price":receipt.price,"fill_amount":receipt.amount,
                        "filled_at":receipt.occurred_at,"broker_order_id":receipt.order_id or None}.items())
                    revision = "CONFLICT" if changed or old["review_reason"] else _fill_revision(old, receipt)
                    if revision != "CONFLICT":
                        _event(cur,key,digest,revision,old,receipt.raw)
                        if revision == "DUPLICATE":
                            duplicates += 1
                        else:
                            cur.execute("""UPDATE ab_broker_fills SET commission=%s,tax=%s,transfer_fee=%s,other_fee=%s,
                              fee_complete=%s,missing_fee_fields=%s::jsonb,raw_row=%s::jsonb,file_sha256=%s WHERE receipt_key=%s""",
                              (receipt.commission,receipt.tax,receipt.transfer_fee,receipt.other_fee,receipt.fee_complete,
                               json.dumps(receipt.missing_fee_fields),raw_json,digest,key))
                            updates += 1
                        continue
                    reason = "FILL_REVISION_CONFLICT"
                _event(cur,key,digest,"CONFLICT",old,receipt.raw,reason)
                cur.execute(f"UPDATE {table} SET review_reason=%s WHERE receipt_key=%s",(reason,key))
                conflicts += 1
                continue
            if receipt.kind == "ORDER":
                cur.execute(
                    """INSERT INTO ab_broker_orders(
                       receipt_key,file_sha256,broker,account_alias,broker_order_id,trade_date,order_at,
                       code,side,order_price,order_qty,filled_qty,order_status,raw_row,status_updated_at)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
                       ON CONFLICT(receipt_key) DO NOTHING""",
                    (key,digest,broker,account_alias,receipt.order_id,receipt.trade_date,receipt.occurred_at,
                     receipt.code,receipt.side,receipt.price or None,receipt.quantity,receipt.filled_qty,
                     receipt.status,raw_json,receipt.updated_at),
                )
            else:
                cur.execute(
                    """INSERT INTO ab_broker_fills(
                       receipt_key,file_sha256,broker,account_alias,broker_trade_id,broker_order_id,
                       trade_date,filled_at,code,side,fill_price,fill_qty,fill_amount,
                       commission,tax,transfer_fee,other_fee,raw_row,fee_complete,missing_fee_fields)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb)
                       ON CONFLICT(receipt_key) DO NOTHING""",
                    (key,digest,broker,account_alias,receipt.trade_id,receipt.order_id or None,
                     receipt.trade_date,receipt.occurred_at,receipt.code,receipt.side,receipt.price,
                     receipt.quantity,receipt.amount,receipt.commission,receipt.tax,
                     receipt.transfer_fee,receipt.other_fee,raw_json,receipt.fee_complete,json.dumps(receipt.missing_fee_fields)),
                )
            _event(cur,key,digest,"IMPORTED",None,receipt.raw)
    return {"status": "imported", "rows": len(parsed), "sha256": digest,
            "conflicts":conflicts,"updates":updates,"duplicates":duplicates}


def _fill_for_review(row: dict) -> dict:
    """Restore status from the archived export. Legacy fills have no status column."""
    try:
        receipt = _archived_fill(row)
    except (ValueError, ArithmeticError):
        # Older imports accepted malformed fees. Do not certify those amounts.
        return {**row, "fee_complete": False,
                "review_reason": row.get("review_reason") or "INVALID_FILL_RECEIPT"}
    return {**row, "order_status": receipt.status, "order_qty": receipt.declared_order_qty,
            "declared_order_at": receipt.declared_order_at,
            "fee_complete": row["fee_complete"] and receipt.fee_complete}


def reconcile(conn) -> dict:
    counts = {"fills_linked":0,"fills_ambiguous":0,"fills_still_unmatched":0,
              "orders_linked":0,"orders_ambiguous":0,"orders_still_unmatched":0}
    with atomic(conn),conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('ab_receipt_import'))")
        # BUY orders can be linked by a unique sent plan. SELL orders are linked
        # through their matched fills afterwards, never to that day's new BUY plan.
        for table,clock,prefix in (("ab_broker_orders","order_at","orders"),("ab_broker_fills","filled_at","fills")):
            cur.execute(f"SELECT * FROM {table} WHERE match_status='UNMATCHED' ORDER BY {clock},receipt_key")
            for row in _rows(cur):
                if table == "ab_broker_orders" and row["side"] == "SELL":
                    continue
                if row["side"] == "BUY":
                    at = row[clock]
                    if table == "ab_broker_fills":
                        at = _fill_for_review(row).get("declared_order_at") or at
                    cur.execute("SELECT plan_key FROM ab_execution_plans WHERE code=%s AND plan_date=%s AND sent_at<=%s",
                                (row["code"],row["trade_date"],at))
                else:
                    cur.execute("""SELECT DISTINCT plan_key FROM ab_broker_fills WHERE code=%s AND side='BUY'
                        AND match_status='MATCHED' AND broker=%s AND account_alias=%s AND filled_at<=%s""",
                        (row["code"],row["broker"],row["account_alias"],row[clock]))
                candidates=[item[0] for item in cur.fetchall()]
                if len(candidates)==1:
                    cur.execute(f"UPDATE {table} SET plan_key=%s,match_status='MATCHED',match_rule=%s WHERE receipt_key=%s",
                                (candidates[0],"unique_plan_after_delivery" if row["side"]=="BUY" else "unique_account_buy_lot",row["receipt_key"]))
                    counts[prefix+"_linked"]+=1
                elif len(candidates)>1:
                    cur.execute(f"UPDATE {table} SET match_status='AMBIGUOUS' WHERE receipt_key=%s",(row["receipt_key"],))
                    counts[prefix+"_ambiguous"]+=1
                else:
                    counts[prefix+"_still_unmatched"]+=1
        cur.execute("SELECT * FROM ab_broker_orders WHERE side='SELL' AND match_status='UNMATCHED'")
        for row in _rows(cur):
            cur.execute("""SELECT DISTINCT plan_key FROM ab_broker_fills WHERE broker=%s AND account_alias=%s
               AND trade_date=%s AND broker_order_id=%s AND side='SELL' AND match_status='MATCHED'""",
               (row["broker"],row["account_alias"],row["trade_date"],row["broker_order_id"]))
            plans=[item[0] for item in cur.fetchall()]
            if len(plans)==1:
                cur.execute("UPDATE ab_broker_orders SET plan_key=%s,match_status='MATCHED',match_rule='linked_fill_order_id' WHERE receipt_key=%s",(plans[0],row["receipt_key"]))
                counts["orders_linked"]+=1
            else:
                counts["orders_still_unmatched"]+=1
        cur.execute("SELECT plan_key,sent_at FROM ab_execution_plans ORDER BY sent_at")
        for plan_key, sent_at in cur.fetchall():
            cur.execute("SELECT * FROM ab_broker_fills WHERE plan_key=%s AND match_status='MATCHED'",(plan_key,))
            fills = [_fill_for_review(row) for row in _rows(cur)]
            for fill in fills:
                if (fill.get("declared_order_at") or fill["filled_at"]) < sent_at:
                    fill["review_reason"] = fill.get("review_reason") or "INVALID_FILL_RECEIPT"
            cur.execute("SELECT * FROM ab_broker_orders WHERE plan_key=%s AND match_status='MATCHED'",(plan_key,))
            result=evaluate_sample(fills,_rows(cur))
            columns=",".join(f"{key}=%s" for key in result)
            cur.execute(f"UPDATE ab_forward_samples SET {columns},updated_at=now() WHERE plan_key=%s",(*result.values(),plan_key))
    return counts


def progress(conn, target: int = TARGET_SAMPLE_COUNT) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            """SELECT COUNT(*),COUNT(DISTINCT p.signal_date),
                      COUNT(*) FILTER (WHERE s.sample_status='WAITING_FOR_RECEIPT'),
                      COUNT(*) FILTER (WHERE s.entry_filled_qty>0),
                      COUNT(*) FILTER (WHERE s.sample_status='CLOSED_VERIFIED'),
                      COUNT(*) FILTER (WHERE s.sample_status='ORDER_NO_FILL_VERIFIED'),
                      COUNT(*) FILTER (WHERE s.ambiguity_note IS NOT NULL)
               FROM ab_execution_plans p JOIN ab_forward_samples s USING(plan_key)
               WHERE p.cohort='PROSPECTIVE'"""
        )
        total, signal_days, waiting, filled, closed, no_fill, ambiguities = cur.fetchone()
        cur.execute("SELECT COUNT(*) FROM ab_execution_plans WHERE cohort='HISTORICAL_RECOVERY'")
        historical = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM ab_broker_fills WHERE match_status='AMBIGUOUS'")
        ambiguous_receipts = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM ab_broker_orders WHERE match_status='AMBIGUOUS'")
        ambiguous_orders = cur.fetchone()[0]
    return {
        "prospective_samples": total, "historical_recovery_samples": historical,
        "distinct_prospective_signal_dates": signal_days,
        "target_samples": target, "remaining_to_target": max(0, target-closed-no_fill),
        "registered_plans_target_reached":total >= target,
        "verified_outcome_samples":closed+no_fill,
        "target_reached": closed+no_fill >= target, "waiting_for_receipt": waiting,
        "entry_filled_verified": filled, "closed_verified": closed, "no_fill_verified": no_fill,
        "ambiguous_samples": ambiguities, "ambiguous_fills": ambiguous_receipts,
        "ambiguous_orders": ambiguous_orders,
        "profitability_validated": False,
    }


def schema_ready(conn) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('ab_broker_receipt_events') IS NOT NULL")
        return bool(cur.fetchone()[0])


def receipt_status(conn) -> dict:
    """Strictly read-only state for operational/periodic review reports."""
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM ab_broker_receipt_files")
        files=cur.fetchone()[0]
        cur.execute("""SELECT COUNT(*),COUNT(*) FILTER(WHERE NOT fee_complete),
          COUNT(*) FILTER(WHERE match_status='UNMATCHED'),COUNT(*) FILTER(WHERE match_status='AMBIGUOUS'),
          COUNT(*) FILTER(WHERE review_reason IS NOT NULL) FROM ab_broker_fills""")
        fills,fee_incomplete,unmatched,ambiguous,conflicting_fills=cur.fetchone()
        cur.execute("""SELECT COUNT(*),COUNT(*) FILTER(WHERE match_status='UNMATCHED'),
          COUNT(*) FILTER(WHERE match_status='AMBIGUOUS'),COUNT(*) FILTER(WHERE review_reason IS NOT NULL)
          FROM ab_broker_orders""")
        orders,order_unmatched,order_ambiguous,conflicting_orders=cur.fetchone()
        cur.execute("SELECT COUNT(*) FROM ab_broker_receipt_events WHERE event_kind='CONFLICT'")
        conflict_events=cur.fetchone()[0]
        cur.execute("SELECT sample_status,COUNT(*) FROM ab_forward_samples GROUP BY sample_status")
        samples=dict(cur.fetchall())
    review_samples=samples.get("REVIEW_REQUIRED",0)
    issues=fee_incomplete+unmatched+ambiguous+conflicting_fills+order_unmatched+order_ambiguous+conflicting_orders+review_samples
    return {"status":"AWAITING_BROKER_EXPORT" if not (orders or fills) else "REVIEW_REQUIRED" if issues else "RECEIPTS_IMPORTED",
            "total_receipt_files":files,"orders":orders,"fills":fills,"fee_incomplete":fee_incomplete,
            "total_orders":orders,"total_fills":fills,"review_required_samples":review_samples,
            "receipt_conflicts":conflicting_fills+conflicting_orders,"conflict_events":conflict_events,
            "unmatched":unmatched+order_unmatched,"ambiguous":ambiguous+order_ambiguous,"sample_status_counts":samples,
            "orders_submitted":0,"holdings_modified":False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--install-schema", action="store_true")
    parser.add_argument("--sync-plans", action="store_true")
    parser.add_argument("--inbox", type=Path)
    parser.add_argument("--broker", default="generic_csv")
    parser.add_argument("--account-alias", default="primary")
    parser.add_argument("--target", type=int, default=TARGET_SAMPLE_COUNT)
    parser.add_argument("--status",action="store_true",help="Read-only status; never import, sync or reconcile")
    args = parser.parse_args()
    if args.status and (args.install_schema or args.sync_plans or args.inbox):
        parser.error("--status cannot be combined with mutating options")
    if args.inbox and (not args.broker or not args.account_alias):
        parser.error("--broker and --account-alias are required for receipt import")
    from core.l2_pg import connection
    report: dict[str, object] = {"mode": "SHADOW", "orders_submitted": 0, "holdings_modified": False}
    with connection() as conn:
        if args.install_schema:
            install_schema(conn, Path(__file__).with_name("ab_execution_receipt_schema.sql"))
            report["schema"] = "installed"
        if not schema_ready(conn):
            print(json.dumps({**report,"status":"SCHEMA_UPGRADE_REQUIRED"},ensure_ascii=False,indent=2))
            return 2
        if args.sync_plans:
            report["new_plans"] = sync_plans(conn, args.workspace)
        imports = []
        if args.inbox:
            for path in sorted(args.inbox.iterdir()):
                if path.is_file() and path.suffix.lower() in {".csv", ".xlsx", ".xlsm"}:
                    imports.append({"file": path.name, **import_receipt_file(conn, path, broker=args.broker, account_alias=args.account_alias)})
        report["imports"] = imports
        if not args.status:
            report["reconcile"] = reconcile(conn)
        report["progress"] = progress(conn, args.target)
        report["receipts"] = receipt_status(conn)
    print(json.dumps(report, ensure_ascii=False, default=str, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
