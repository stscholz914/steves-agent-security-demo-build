"""Self-test for the reconciliation, with no database and no tenant: python estate/selftest.py

Builds a small invented estate, writes an approved list with deliberate mismatches (make_approved_list.py), reconciles it and
checks that every planned finding is reported and that agents left alone produce no finding. With --write-samples it also
saves the invented estate, list and plan next to this file, so the repository shows what the files look like.
"""
import csv
import datetime as dt
import json
import os
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from make_approved_list import COLUMNS, plan  # noqa: E402
from ui.reconcile import reconcile  # noqa: E402

NOW = dt.datetime(2026, 1, 15, 12, 0, tzinfo=dt.timezone.utc)
OWNERS = ["alex.rivera@example.invalid", "sam.okafor@example.invalid", "jo.lindqvist@example.invalid"]


def gid(*parts):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "sample/" + "/".join(parts)))


def synthetic_estate():
    names = ["Claims Intake Agent", "Account Servicing Agent", "Participant FAQ Agent", "Statement Summary Agent", "Rollover Helper",
             "Contribution Review Agent", "Compliance Notes Agent", "Beneficiary Update Agent", "Fee Disclosure Agent", "Onboarding Guide",
             "Retirement Projection Agent", "Service Desk Triage Agent", "Meeting Notes Agent", "Forms Assistant"]
    out = []
    for i, n in enumerate(names):
        owner = OWNERS[i % 3]
        out.append({"key": gid(n), "agent_id": gid(n), "name": n, "aliases": [n.lower()], "blueprint_id": gid("bp", n), "platform": ["Copilot Studio", "Foundry"][i % 2],
                    "kind": "agent-identity", "state": "enabled", "owners": [{"id": gid("u", owner), "name": None, "upn": owner}],
                    "sponsors": [{"id": gid("u", OWNERS[(i + 1) % 3]), "name": None, "upn": OWNERS[(i + 1) % 3]}], "sources": ["registry identity"],
                    "activity": {"entra": {"last": NOW - dt.timedelta(days=i % 9), "records": 3}} if i % 3 == 0 else {},
                    "last_activity": NOW - dt.timedelta(days=i % 9) if i % 3 == 0 else None, "devices": None})
    out.append({"key": "package:p1", "agent_id": None, "name": "Vendor Support Bot", "aliases": ["vendor support bot"], "blueprint_id": None, "platform": "AmazonBedrock",
                "kind": "package-only", "state": "enabled", "owners": [], "sponsors": None, "sources": ["registry package"], "activity": {}, "last_activity": None, "devices": None})
    out.append({"key": "local:vendor:coding assistant", "agent_id": None, "name": "Coding Assistant", "aliases": ["coding assistant"], "blueprint_id": None, "platform": "Local",
                "kind": "local", "state": "observed", "owners": None, "sponsors": None, "sources": ["Defender alert evidence"],
                "activity": {"security": {"last": NOW - dt.timedelta(days=1), "records": 2}}, "last_activity": NOW - dt.timedelta(days=1), "devices": ["DEVICE-01"]})
    return out


def serial(o):
    return o.isoformat() if isinstance(o, dt.datetime) else str(o)


def check_deleted(estate):
    """A removed agent is not a shadow agent, and an approved agent that was removed is reported as such."""
    gone = dict(estate[0], key="gone-1", agent_id=gid("gone-1"), name="Removed Agent", aliases=["removed agent"], state="deleted", deletedAt=NOW)
    gone2 = dict(estate[1], key="gone-2", agent_id=gid("gone-2"), name="Removed Unlisted Agent", aliases=["removed unlisted agent"], state="deleted", deletedAt=NOW)
    listed = [{"agent_id": gone["agent_id"], "name": "Removed Agent", "blueprint_id": None, "platform": None, "owner": None, "sponsor": None, "approval_status": "approved", "notes": None}]
    kinds = {(f["kind"], f["name"]) for f in reconcile([gone, gone2], listed, now=NOW)["findings"]}
    ok = kinds == {("approved-deleted", "Removed Agent")}
    print("removed agents handled:", "yes" if ok else f"NO, got {kinds}")
    return ok


def main():
    estate = synthetic_estate()
    ok_deleted = check_deleted(estate)
    rows, expected = plan(estate, seed=7)
    result = reconcile(estate, rows, now=NOW)
    found = {(f["kind"], f["name"]) for f in result["findings"]}
    missing = [e for e in expected if (e["kind"], e["name"]) not in found]
    planned = {(e["kind"], e["name"]) for e in expected}
    extras = [f for f in result["findings"] if (f["kind"], f["name"]) not in planned]
    print(f"estate {result['estateAgents']} agents, list {result['listRows']} rows, planned {len(expected)} findings")
    for f in result["findings"]:
        print(f"  {f['severity']:<6} {f['kind']:<19} {f['name']}")
    print("counts:", result["counts"])
    ok = not missing and not extras and ok_deleted
    print("every planned finding reported:", "yes" if not missing else f"NO, missing {missing}")
    print("nothing reported that was not planned:", "yes" if not extras else f"NO, extras {[(f['kind'], f['name']) for f in extras]}")
    if "--write-samples" in sys.argv:
        json.dump(estate, open(os.path.join(HERE, "sample-estate.json"), "w", encoding="utf-8"), indent=2, default=serial)
        with open(os.path.join(HERE, "approved-agents.sample.csv"), "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, COLUMNS)
            w.writeheader()
            w.writerows(rows)
        json.dump({"seed": 7, "expected": expected}, open(os.path.join(HERE, "expected-findings.sample.json"), "w", encoding="utf-8"), indent=2)
        print("samples written")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
