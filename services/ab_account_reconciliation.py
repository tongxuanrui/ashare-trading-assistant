"""Compare explicit broker account exports with PG holdings, without modifying them."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from services.ab_execution_receipt_service import (
    CN_TZ, _rows, atomic, decimal_value, file_sha256, int_value, normalize_code, read_rows,
)


def parse_positions(rows: list[dict]) -> list[dict]:
    fields={"code":("code","证券代码","股票代码"),"quantity":("quantity","证券数量","股票余额","持仓数量"),
            "cost_price":("cost_price","成本价","成本价格"),"last_price":("last_price","市价","当前价"),
            "market_value":("market_value","证券市值","市值"),"unrealized_pnl":("unrealized_pnl","浮动盈亏","持仓盈亏")}
    result=[]; seen=set()
    for raw in rows:
        item={key:next((raw[name] for name in names if raw.get(name) not in (None,"")),None) for key,names in fields.items()}
        code=normalize_code(item["code"])
        if code in seen:
            raise ValueError(f"duplicate normalized position code {code}; review export account scope")
        seen.add(code)
        if item["quantity"] is None:
            raise ValueError("broker quantity is required")
        quantity=int_value(item["quantity"])
        if quantity<0:
            raise ValueError("negative stock quantity requires manual review")
        result.append({"code":code,"quantity":quantity,
                       **{key:str(decimal_value(item[key])) if item[key] is not None else None
                          for key in ("cost_price","last_price","market_value","unrealized_pnl")},
                       "raw":raw})
    return result


def import_snapshot(conn,path:Path,*,broker:str,account_alias:str,owner:str,snapshot_at:datetime,complete_export:bool=False)->dict:
    if not all((broker,account_alias,owner)) or snapshot_at.tzinfo is None:
        raise ValueError("broker, account_alias, explicit owner and timezone-aware snapshot_at are required")
    if snapshot_at>datetime.now(CN_TZ):
        raise ValueError("future snapshot timestamp is invalid")
    positions=parse_positions(read_rows(path)); digest=file_sha256(path)
    key=hashlib.sha256(f"{broker}|{account_alias}|{snapshot_at.isoformat()}|{digest}".encode()).hexdigest()
    with atomic(conn),conn.cursor() as cur:
        cur.execute("SELECT owner,complete_export FROM ab_account_snapshots WHERE snapshot_key=%s",(key,))
        prior=cur.fetchone()
        if prior and prior != (owner,complete_export):
            raise ValueError("snapshot provenance differs from its previous import")
        cur.execute("""INSERT INTO ab_account_snapshots(snapshot_key,broker,account_alias,owner,snapshot_at,
          complete_export,source_file,source_sha256,positions) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
          ON CONFLICT(snapshot_key) DO NOTHING""",
          (key,broker,account_alias,owner,snapshot_at,complete_export,str(path),digest,json.dumps(positions,ensure_ascii=False,default=str)))
        inserted=cur.rowcount
    return {"status":"IMPORTED" if inserted else "ALREADY_IMPORTED","positions":len(positions),"snapshot_key":key}


def compare_positions(broker_rows,production_rows,*,complete_export:bool,quantity_field="quantity")->dict:
    broker={row["code"]:row for row in broker_rows}; production={}; issues=[]
    for row in production_rows:
        code=normalize_code(row["code"])
        if code in production:
            issues.append({"code":code,"field":"code","reason":"DUPLICATE_NORMALIZED_PRODUCTION_CODE"})
            continue
        production[code]=row
    codes=set(broker)|set(production) if complete_export else set(broker)
    for code in sorted(codes):
        left=broker.get(code,{}); right=production.get(code,{})
        bqty=left.get("quantity",0); pqty=right.get(quantity_field) or 0
        if bqty!=pqty:
            issues.append({"code":code,"field":"quantity","broker":bqty,"production":pqty})
        if code in broker and code in production:
            for field in ("cost_price","market_value","unrealized_pnl"):
                if left.get(field) is not None and right.get(field) is not None:
                    lv=decimal_value(left[field]); rv=decimal_value(right[field])
                    if abs(lv-rv)>Decimal("0.01"):
                        issues.append({"code":code,"field":field,"broker":str(lv),"production":str(rv),
                                       "note":"Cost and PnL definitions/timestamps require human reconciliation"})
    return {"compared_codes":len(codes),"complete_export":complete_export,"differences":issues,
            "status":"DIFFERENCES_REQUIRE_REVIEW" if issues else "MATCHED_FIELDS" if complete_export else "PARTIAL_EXPORT_MATCHED_FIELDS"}


def reconcile_positions(conn)->dict:
    """Pure reads: evidence comparison only, including stale/missing export state."""
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('ab_account_snapshots') IS NOT NULL")
        if not cur.fetchone()[0]:
            return {"status":"SCHEMA_UPGRADE_REQUIRED","holdings_modified":False}
        cur.execute("""SELECT DISTINCT ON(broker,account_alias) * FROM ab_account_snapshots
                       ORDER BY broker,account_alias,snapshot_at DESC,imported_at DESC""")
        snapshots=_rows(cur)
        if not snapshots:
            return {"status":"AWAITING_BROKER_EXPORT","accounts":[],"holdings_modified":False}
        accounts=[]
        for snapshot in snapshots:
            cur.execute("SELECT * FROM current_positions WHERE owner=%s",(snapshot["owner"],))
            current=_rows(cur)
            cur.execute("""SELECT DISTINCT ON(code) code,owner,total_after,cost_price,ts FROM holdings
                           WHERE owner=%s ORDER BY code,ts DESC""",(snapshot["owner"],))
            ledger=_rows(cur)
            issues=[]
            if sum(item["owner"]==snapshot["owner"] for item in snapshots)>1:
                issues.append("MULTIPLE_BROKER_ACCOUNTS_MAP_TO_SAME_OWNER")
            cur.execute("SELECT COUNT(DISTINCT source_sha256) FROM ab_account_snapshots WHERE broker=%s AND account_alias=%s AND snapshot_at=%s",
                        (snapshot["broker"],snapshot["account_alias"],snapshot["snapshot_at"]))
            if cur.fetchone()[0]>1:
                issues.append("CONFLICTING_EXPORTS_AT_SAME_TIMESTAMP")
            if (datetime.now(CN_TZ)-snapshot["snapshot_at"]).total_seconds()>86400:
                issues.append("SNAPSHOT_OLDER_THAN_24H")
            for row in current:
                if row.get("updated_at"):
                    updated=row["updated_at"] if isinstance(row["updated_at"],datetime) else datetime.fromisoformat(str(row["updated_at"]))
                    if updated.tzinfo is None:
                        updated=updated.replace(tzinfo=CN_TZ)
                    if updated>snapshot["snapshot_at"]:
                        issues.append("PRODUCTION_UPDATED_AFTER_SNAPSHOT")
                        break
            accounts.append({"broker":snapshot["broker"],"account_alias":snapshot["account_alias"],"owner":snapshot["owner"],
                "snapshot_at":snapshot["snapshot_at"].isoformat(),"source_sha256":snapshot["source_sha256"],"timing_issues":issues,
                "current_positions":compare_positions(snapshot["positions"],current,complete_export=snapshot["complete_export"]),
                "holdings":compare_positions(snapshot["positions"],ledger,complete_export=snapshot["complete_export"],quantity_field="total_after")})
    return {"status":"SHADOW_COMPARISON","accounts":accounts,"holdings_modified":False,
            "note":"Differences are evidence for review, not authorization to change positions; unrealized PnL is not realized PnL."}


def main()->int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-schema",action="store_true")
    parser.add_argument("--import-file",type=Path)
    parser.add_argument("--broker"); parser.add_argument("--account-alias"); parser.add_argument("--owner")
    parser.add_argument("--snapshot-at",help="Broker snapshot timestamp with timezone, e.g. 2026-10-09T15:00:00+08:00")
    parser.add_argument("--complete-export",action="store_true",help="Explicitly attest this export covers the entire account")
    parser.add_argument("--status",action="store_true")
    args=parser.parse_args()
    if args.status and (args.install_schema or args.import_file):
        parser.error("--status is read-only")
    if args.import_file and not all((args.broker,args.account_alias,args.owner,args.snapshot_at)):
        parser.error("import requires --broker --account-alias --owner --snapshot-at")
    from core.l2_pg import connection
    result={"mode":"SHADOW","holdings_modified":False}
    with connection() as conn:
        if args.install_schema:
            with atomic(conn),conn.cursor() as cur:
                cur.execute(Path(__file__).with_name("ab_account_reconciliation_schema.sql").read_text(encoding="utf-8"))
        if args.import_file:
            result["import"]=import_snapshot(conn,args.import_file,broker=args.broker,account_alias=args.account_alias,
               owner=args.owner,snapshot_at=datetime.fromisoformat(args.snapshot_at),complete_export=args.complete_export)
        result["reconciliation"]=reconcile_positions(conn)
    print(json.dumps(result,ensure_ascii=False,default=str,indent=2))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
