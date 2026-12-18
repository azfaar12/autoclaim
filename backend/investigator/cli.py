"""Commands: verify | migrate | import | coverage   (run with: uv run python -m investigator.cli <cmd>)"""
from __future__ import annotations
import argparse, json, sys
from investigator.ingest import manifest
from investigator.db import connection as db


def cmd_verify(a):
    res = manifest.verify(check_pages=True)
    bad = [c for c in res if not c.ok]
    print(f"files={len(res)} ok={len(res) - len(bad)} pages={sum(c.pages or 0 for c in res)}")
    for c in bad:
        print("FAIL", c.file, c.problems)
    for u in manifest.unretrieved():
        print("UNRETRIEVED", u["file"], u["error"][:60])
    return 1 if bad else 0


def cmd_migrate(a):
    from investigator.db import migrate
    if a.status:
        migrate.current(); migrate.history()
    else:
        migrate.upgrade(a.revision)
    return 0


def cmd_fetch(a):
    from investigator.ingest import fetch
    print(json.dumps(fetch.fetch_all(), indent=1)); return 0


def cmd_import(a):
    from investigator.ingest import ingest
    s = ingest.run_import(only=a.only or None, force=a.force)
    print(json.dumps(s, indent=1, default=str))
    return 0 if s["status"] == "ok" else 1


def cmd_coverage(a):
    with db.connect() as c:
        for label, sql in [
            ("sources", "select count(*) from sources"),
            ("current source versions", "select count(*) from source_versions where is_current"),
            ("passages", "select count(*) from passages"),
            ("verified sales tables", "select count(*) from source_tables where review_status='verified'"),
            ("tables needing review", "select count(*) from source_tables where review_status<>'verified'"),
            ("sales observations", "select count(*) from sales_observations"),
            ("financial facts", "select count(*) from financial_facts"),
            ("campaigns", "select count(*) from campaigns"),
            ("campaign vehicle rows", "select count(*) from campaign_vehicle_rows"),
            ("dealer notices", "select count(*) from dealer_notices"),
            ("coverage gaps", "select count(*) from coverage_gaps")]:
            print(f"{label:28} {c.execute(sql).fetchone()[0]:>10,}")
        print("\nsales periods by company:")
        for r in c.execute("select company_id, array_agg(distinct period order by period) filter (where period_type='quarter') from sales_observations where level='company_total' group by 1"):
            print(" ", r[0], r[1])
        print("\nlast run:", c.execute("select status, finished_at, counts from ingestion_runs order by started_at desc limit 1").fetchone())
        print("\nreview flags:")
        for r in c.execute("select s.file, sv.review_flags from source_versions sv join sources s on s.id=sv.source_id where sv.is_current and jsonb_array_length(sv.review_flags)>0"):
            print(" ", r[0], r[1])
        print("\ngaps:")
        for r in c.execute("select company, period, origin, left(reason, 110) from coverage_gaps order by origin, company, period"):
            print(" ", r)
    return 0


def cmd_purge_orphans(a):
    from investigator.ingest import purge
    print(json.dumps(purge.sweep_orphans(dry_run=a.dry_run), indent=1))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="investigator")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("verify").set_defaults(fn=cmd_verify)
    m = sub.add_parser("migrate"); m.add_argument("--status", action="store_true"); m.add_argument("revision", nargs="?", default="head"); m.set_defaults(fn=cmd_migrate)
    i = sub.add_parser("import"); i.add_argument("--only", nargs="*"); i.add_argument("--force", action="store_true"); i.set_defaults(fn=cmd_import)
    sub.add_parser("fetch").set_defaults(fn=cmd_fetch)
    o = sub.add_parser("purge-orphans"); o.add_argument("--dry-run", action="store_true"); o.set_defaults(fn=cmd_purge_orphans)
    sub.add_parser("coverage").set_defaults(fn=cmd_coverage)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
