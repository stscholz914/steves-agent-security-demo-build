"""Load Stage D inputs into the control plane database: an approved-agent list and/or a scripted-transaction manifest.

It signs in as the database's Microsoft Entra administrator (your Azure CLI sign-in), the same way init-db.py does, because the
web app's role can only read these tables. Every load adds rows; nothing is changed or deleted, so older lists stay as history.
Run it while your IP has a temporary firewall rule (50-deploy-core.ps1 shows how); the statements are in the audit trail.

Usage:
  python load-seed.py --host <fqdn> --admin <upn> --approved approved.csv --name "Sample approved list"
  python load-seed.py --host <fqdn> --admin <upn> --manifest manifest.jsonl --run-id rcp-run-001 --description "20 scripted transactions"
"""
import argparse
import csv
import json
import shutil
import subprocess
import sys

import psycopg

STATUSES = {"approved", "conditional", "pending", "revoked", "retired"}


def token():
    az = shutil.which("az.cmd") or shutil.which("az")
    out = subprocess.run([az, "account", "get-access-token", "--resource-type", "oss-rdbms", "--query", "accessToken", "-o", "tsv"], capture_output=True, text=True)
    if out.returncode:
        sys.exit("Could not get an Entra token for PostgreSQL: " + out.stderr[-300:])
    return out.stdout.strip()


def load_approved(conn, path, name, admin):
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig", newline="")))
    bad = [r for r in rows if (r.get("approval_status") or "").strip().lower() not in STATUSES or not (r.get("name") or "").strip()]
    if bad:
        sys.exit(f"{len(bad)} row(s) have no name or an approval_status outside {sorted(STATUSES)}, first: {bad[0]}")
    list_id = conn.execute("INSERT INTO approved_list (name, source, loaded_by, row_count) VALUES (%s, %s, %s, %s) RETURNING list_id",
                           (name, path.replace("\\", "/").split("/")[-1], admin, len(rows))).fetchone()[0]
    for i, r in enumerate(rows, 1):
        conn.execute("""INSERT INTO approved_agent (list_id, row_no, agent_id, name, blueprint_id, platform, owner, sponsor, approval_status, notes)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                     (list_id, i, (r.get("agent_id") or "").strip().lower() or None, r["name"].strip(), (r.get("blueprint_id") or "").strip().lower() or None,
                      (r.get("platform") or "").strip() or None, (r.get("owner") or "").strip() or None, (r.get("sponsor") or "").strip() or None,
                      r["approval_status"].strip().lower(), (r.get("notes") or "").strip() or None))
    print(f"approved list {list_id}: {len(rows)} rows loaded as '{name}'")


def load_manifest(conn, path, run_id, description, admin, scenarios):
    txs = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    if not txs:
        sys.exit("The manifest is empty.")
    conn.execute("INSERT INTO scripted_run (run_id, agent_id, blueprint_id, description, registered_by) VALUES (%s, %s, %s, %s, %s)",
                 (run_id, txs[0].get("agent_id"), txs[0].get("blueprint_id"), description, admin))
    for t in txs:
        conn.execute("""INSERT INTO scripted_transaction (run_id, tx_id, session_id, agent_id, scenario, tool, turns, expect_outcome, started_at, ended_at,
                                                         token_correlation_id, user_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                     (run_id, t["tx_id"], t["session_id"], t.get("agent_id"), scenarios.get(t["tx_id"]) or t.get("scenario") or "S1", t.get("tool"), t.get("turns"),
                      t.get("expect_outcome"), t.get("started_at"), t.get("ended_at"), t.get("token_correlation_id"), t.get("user_id")))
    print(f"scripted run {run_id}: {len(txs)} transactions registered")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--admin", required=True)
    ap.add_argument("--db", default="rcp")
    ap.add_argument("--approved")
    ap.add_argument("--name", default="Approved-agent list")
    ap.add_argument("--manifest")
    ap.add_argument("--run-id")
    ap.add_argument("--description", default="")
    ap.add_argument("--scenarios", help="optional JSON file {tx_id: scenario label}")
    a = ap.parse_args()
    if not (a.approved or a.manifest):
        sys.exit("Give --approved and/or --manifest.")
    if a.manifest and not a.run_id:
        sys.exit("--manifest needs --run-id.")
    scenarios = json.load(open(a.scenarios, encoding="utf-8")) if a.scenarios else {}
    with psycopg.connect(host=a.host, dbname=a.db, user=a.admin, password=token(), sslmode="require", connect_timeout=20) as conn:
        if a.approved:
            load_approved(conn, a.approved, a.name, a.admin)
        if a.manifest:
            load_manifest(conn, a.manifest, a.run_id, a.description, a.admin, scenarios)
        conn.commit()


if __name__ == "__main__":
    main()
