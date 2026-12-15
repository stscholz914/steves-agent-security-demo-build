"""Build an approved-agent list from an estate, with deliberate mismatches, and say which findings it should produce.

The approved list is the stand-in for the registry platform's list of sanctioned agents. A reconciliation test needs a list
that is wrong in known ways, so this writes one: a copy of the estate as "approved", then changes that a reviewer should catch.
It also writes the plan (the findings the reconciliation must report). The gate for scenario S2 is that every planned finding
is reported.

Input is the estate, either a JSON file saved from GET /api/estate (--estate) or read live from the database (--host, --user).
Output is a CSV (columns: agent_id, name, blueprint_id, platform, owner, sponsor, approval_status, notes) and a plan JSON.

Examples
  python make_approved_list.py --estate sample-estate.json --out approved-agents.sample.csv --plan expected-findings.sample.json
  python make_approved_list.py --host <server>.postgres.database.azure.com --user <upn> --protect "^MyTestAgent" --out approved.csv --plan plan.json
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sys
import uuid

COLUMNS = ["agent_id", "name", "blueprint_id", "platform", "owner", "sponsor", "approval_status", "notes"]
FICTIONAL_OWNER = "former.owner@example.invalid"
FICTIONAL_SPONSOR = "former.sponsor@example.invalid"
# How many agents each deliberate change touches. Each takes a different agent, so one agent shows one problem.
RECIPE = [("shadow", 3), ("revoked-active", 1), ("pending-active", 1), ("blueprint-mismatch", 1), ("id-mismatch", 1),
          ("owner-mismatch", 2), ("sponsor-mismatch", 1), ("name-mismatch", 1), ("platform-mismatch", 1)]
GHOSTS = ["Treasury Reconciliation Agent", "Plan Servicing Assistant"]


def person(people):
    """The listed person for an agent: the registry's first owner by user name, else display name, else object ID."""
    if not people:
        return ""
    p = people[0]
    return p.get("upn") or p.get("name") or p.get("id") or ""


def rank(seed, name):
    return hashlib.sha256(f"{seed}:{name}".encode()).hexdigest()


def plan(estate, seed=1, protect=None):
    """Returns (rows, expected). Deterministic for the same estate and seed."""
    keep = re.compile(protect, re.I) if protect else None
    listable = [e for e in estate if e["kind"] in ("agent-identity", "package-only", "local") and e.get("name")]
    pool = sorted([e for e in listable if e["kind"] == "agent-identity" and e["state"] == "enabled" and not (keep and keep.search(e["name"]))],
                  key=lambda e: rank(seed, e["name"]))
    owners = [e for e in pool if e.get("owners")]
    sponsors = [e for e in pool if e.get("sponsors")]
    used, chosen = set(), {}
    for kind, n in RECIPE:
        source = owners if kind == "owner-mismatch" else sponsors if kind == "sponsor-mismatch" else pool
        picks = [e for e in source if e["key"] not in used][:n]
        for e in picks:
            used.add(e["key"])
        chosen[kind] = picks
    rows, expected = [], []
    shadow_keys = {e["key"] for e in chosen["shadow"]}
    for e in listable:
        if e["key"] in shadow_keys:
            expected.append({"kind": "shadow", "name": e["name"], "agent_id": e.get("agent_id")})
            continue
        rows.append({"agent_id": e.get("agent_id") or "", "name": e["name"], "blueprint_id": e.get("blueprint_id") or "", "platform": e.get("platform") or "",
                     "owner": person(e.get("owners")), "sponsor": person(e.get("sponsors")), "approval_status": "approved", "notes": ""})
    by_name = {r["name"]: r for r in rows}

    def edit(kind, **fields):
        for e in chosen[kind]:
            by_name[e["name"]].update(fields)
            expected.append({"kind": kind, "name": e["name"], "agent_id": e.get("agent_id")})

    edit("revoked-active", approval_status="revoked")
    edit("pending-active", approval_status="pending")
    for e in chosen["blueprint-mismatch"]:
        by_name[e["name"]]["blueprint_id"] = str(uuid.uuid5(uuid.NAMESPACE_URL, "other-blueprint/" + e["name"]))
        expected.append({"kind": "blueprint-mismatch", "name": e["name"], "agent_id": e.get("agent_id")})
    for e in chosen["id-mismatch"]:
        by_name[e["name"]]["agent_id"] = str(uuid.uuid5(uuid.NAMESPACE_URL, "other-identity/" + e["name"]))
        expected.append({"kind": "id-mismatch", "name": e["name"], "agent_id": e.get("agent_id")})
    edit("owner-mismatch", owner=FICTIONAL_OWNER)
    edit("sponsor-mismatch", sponsor=FICTIONAL_SPONSOR)
    for e in chosen["name-mismatch"]:
        by_name[e["name"]]["name"] = e["name"] + " (renamed)"
        expected.append({"kind": "name-mismatch", "name": e["name"] + " (renamed)", "agent_id": e.get("agent_id")})
    edit("platform-mismatch", platform="Another Platform")
    for g in GHOSTS:
        rows.append({"agent_id": str(uuid.uuid5(uuid.NAMESPACE_URL, "ghost/" + g)), "name": g, "blueprint_id": "", "platform": "", "owner": "", "sponsor": "",
                     "approval_status": "approved", "notes": ""})
        expected.append({"kind": "not-found", "name": g, "agent_id": None})
    rows.sort(key=lambda r: r["name"].lower())
    return rows, expected


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--estate", help="estate JSON saved from GET /api/estate")
    ap.add_argument("--host")
    ap.add_argument("--user")
    ap.add_argument("--tenant", default="")
    ap.add_argument("--exclude", default="", help="regex of agent names to leave out of the estate")
    ap.add_argument("--protect", default="", help="regex of agent names that must stay clean (for example the agent that runs the scripted transactions)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", required=True)
    ap.add_argument("--plan", required=True)
    a = ap.parse_args()
    if a.estate:
        estate = json.load(open(a.estate, encoding="utf-8"))
    elif a.host and a.user:
        os.environ.update(PGHOST=a.host, PGUSER=a.user, RCP_TENANT_ID=a.tenant)
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
        from adapters import db
        from ui import estate as estate_mod
        with db.connect() as conn:
            estate = estate_mod.estate(conn, exclude=a.exclude)
    else:
        sys.exit("Give --estate <file> or --host and --user.")
    rows, expected = plan(estate, a.seed, a.protect)
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        w.writerows(rows)
    json.dump({"seed": a.seed, "expected": expected}, open(a.plan, "w", encoding="utf-8"), indent=2)
    print(f"{len(rows)} rows written to {a.out}; {len(expected)} deliberate findings in {a.plan}")


if __name__ == "__main__":
    main()
