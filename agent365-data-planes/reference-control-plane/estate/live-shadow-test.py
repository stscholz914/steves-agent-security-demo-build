"""Live shadow-agent test (scenario S2, arrival time): create a new agent identity that is not on the approved list, optionally
make it sign in, and time when each plane and the reconciliation first show it.

It creates the agent identity from your existing blueprint, using the blueprint's own credential (the role
AgentIdentity.CreateAsManager). Nothing is created for the control plane itself; the control plane only has to notice.

Needs the same blueprint settings as sdk-agent/agent.py (AGENT365_OBS_TENANT_ID, AGENT365_OBS_BLUEPRINT_CLIENT_ID and
A365_GENERATED_CONFIG or AGENT365_OBS_BLUEPRINT_CLIENT_SECRET), your Azure CLI sign-in as the database administrator, and a
temporary database firewall rule for your IP.

Usage:
  python live-shadow-test.py --host <db fqdn> --user <upn> --name "Live Shadow Test Agent" --sponsor <user object id> [--sign-in] [--delete-after]
Run from the repository's reference-control-plane folder. --delete-after deletes the test agent identity when the test ends.
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "sdk-agent"))
sys.path.insert(0, ROOT)
GRAPH = "https://graph.microsoft.com"


def post(url, fields=None, body=None, token=None, method="POST"):
    data = urllib.parse.urlencode(fields).encode() if fields is not None else (json.dumps(body).encode() if body is not None else None)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if body is not None:
        headers.update({"Content-Type": "application/json", "OData-Version": "4.0"})
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers, method=method), timeout=60) as r:
        text = r.read()
        return json.loads(text) if text else {}


def latest_list(conn):
    row = conn.execute("SELECT list_id FROM approved_list ORDER BY list_id DESC LIMIT 1").fetchone()
    if not row:
        return []
    cols = ["agent_id", "name", "blueprint_id", "platform", "owner", "sponsor", "approval_status", "notes"]
    return [dict(zip(cols, r)) for r in conn.execute(
        "SELECT agent_id, name, blueprint_id, platform, owner, sponsor, approval_status, notes FROM approved_agent WHERE list_id = %s", (row[0],)).fetchall()]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--tenant", default=os.environ.get("AGENT365_OBS_TENANT_ID", ""))
    ap.add_argument("--name", default="Live Shadow Test Agent")
    ap.add_argument("--sponsor", required=True, help="object ID of the user who sponsors the test agent")
    ap.add_argument("--sign-in", action="store_true", help="make the new agent identity sign in (activity turns the finding high)")
    ap.add_argument("--exclude", default=os.environ.get("RCP_ESTATE_EXCLUDE", ""))
    ap.add_argument("--minutes", type=int, default=25, help="how long to watch")
    ap.add_argument("--delete-after", action="store_true")
    a = ap.parse_args()
    blueprint = os.environ.get("AGENT365_OBS_BLUEPRINT_CLIENT_ID") or sys.exit("Set AGENT365_OBS_BLUEPRINT_CLIENT_ID.")
    tenant = a.tenant or sys.exit("Set --tenant or AGENT365_OBS_TENANT_ID.")
    os.environ.update(PGHOST=a.host, PGUSER=a.user, RCP_TENANT_ID=tenant)
    import agent
    from adapters import db
    from ui import estate as est, reconcile as rec

    secret = agent.blueprint_secret()
    token = post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                 {"client_id": blueprint, "client_secret": secret, "scope": f"{GRAPH}/.default", "grant_type": "client_credentials"})["access_token"]
    t0 = dt.datetime.now(dt.timezone.utc)
    created = post(f"{GRAPH}/beta/servicePrincipals/microsoft.graph.agentIdentity", body={
        "displayName": a.name, "agentIdentityBlueprintId": blueprint, "sponsors@odata.bind": [f"{GRAPH}/v1.0/users/{a.sponsor}"]}, token=token)
    aid = created["id"]
    print(f"[{t0:%H:%M:%S}] created agent identity {aid} ({a.name})", flush=True)
    t_signin = None
    if a.sign_in:
        r = agent.TokenResolver(tenant, aid, blueprint, secret)
        r.correlation_id = str(uuid.uuid4())
        t_signin = dt.datetime.now(dt.timezone.utc)
        r()
        print(f"[{t_signin:%H:%M:%S}] the new agent signed in (correlation {r.correlation_id})", flush=True)

    seen, first_finding, high_finding = {}, None, None
    deadline = time.time() + a.minutes * 60
    like = f"%{a.name}%"
    while time.time() < deadline:
        try:
            with db.connect() as conn:
                for p, s, ev, ing in conn.execute("""SELECT plane, source_table, min(event_time), min(ingest_time) FROM canonical_event
                                                     WHERE agent_id = %s OR resource ILIKE %s OR summary ILIKE %s OR actor ILIKE %s GROUP BY 1, 2""",
                                                  (aid, like, like, like)).fetchall():
                    if (p, s) not in seen:
                        seen[(p, s)] = (ev, ing)
                        print(f"[{dt.datetime.now(dt.timezone.utc):%H:%M:%S}] {p}/{s}: event {ev:%H:%M:%S}, stored {ing:%H:%M:%S} (+{(ing - t0).total_seconds():.0f}s from creation)", flush=True)
                result = rec.reconcile(est.estate(conn, exclude=a.exclude), latest_list(conn))
                hit = [f for f in result["findings"] if f["agent_id"] == aid or (f["name"] or "") == a.name]
                now = dt.datetime.now(dt.timezone.utc)
                if hit and not first_finding:
                    first_finding = now
                    print(f"[{now:%H:%M:%S}] reconciliation: {hit[0]['severity']} {hit[0]['kind']} (+{(now - t0).total_seconds():.0f}s)", flush=True)
                if hit and hit[0]["severity"] == "high" and not high_finding:
                    high_finding = now
                    print(f"[{now:%H:%M:%S}] reconciliation: now high (+{(now - t_signin).total_seconds():.0f}s after the sign-in)", flush=True)
        except Exception as e:
            print("read failed:", type(e).__name__, str(e)[:100], flush=True)
        if first_finding and (not a.sign_in or (high_finding and ("entra", "ServicePrincipalSignInLogs") in seen)):
            break
        time.sleep(20)
    print("\nsummary (seconds from creation):")
    print(json.dumps({"agentId": aid, "created": t0.isoformat(), "planes": {f"{p}/{s}": round((ing - t0).total_seconds()) for (p, s), (ev, ing) in seen.items()},
                      "firstFinding": round((first_finding - t0).total_seconds()) if first_finding else None,
                      "highAfterSignIn": round((high_finding - t_signin).total_seconds()) if high_finding and t_signin else None}, indent=2))
    if a.delete_after:
        try:
            post(f"{GRAPH}/v1.0/servicePrincipals/{aid}", token=token, method="DELETE")
            print("test agent identity deleted")
        except urllib.error.HTTPError as e:
            print(f"could not delete the test agent identity with the blueprint's credential (HTTP {e.code}); delete it in the Entra admin center or with: az rest --method DELETE --url {GRAPH}/v1.0/servicePrincipals/{aid}")


if __name__ == "__main__":
    main()
