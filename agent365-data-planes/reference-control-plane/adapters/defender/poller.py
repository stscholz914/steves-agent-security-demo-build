"""Defender hunting poller (plane 3 fallback): advanced hunting through the Microsoft Graph security API -> raw records.

The Defender streaming setting did not carry the agent inventory (AgentsInfo) to the Event Hub in the test tenant: the category
AIAgentsInfo can be switched on, and nothing arrived for an agent that Defender had just written a snapshot for. Hunting
returns it, so this poller reads it on a schedule, as the design's fallback for the Defender plane says. Rows are wrapped in the
same envelope as a streaming record, so the mapping is shared.

Application role needed by the hosted identity: ThreatHunting.Read.All (read-only).
"""
import json
import os
import urllib.request

from adapters.common import credential

INTERVAL = int(os.environ.get("RCP_HUNTING_POLL_SECONDS", "300"))
LOOKBACK_HOURS = int(os.environ.get("RCP_HUNTING_LOOKBACK_HOURS", "48"))
TENANT = os.environ.get("RCP_TENANT_ID", "")
# A trailing slash on the resource makes the platform issue a fresh token, so a role granted a moment ago works at once.
SCOPE = "https://graph.microsoft.com//.default"
QUERIES = {
    "AgentsInfo": "AgentsInfo | where Timestamp > ago({h}h) | where isnotempty(EntraAgentID) or Platform == 'LocalAgents' | top 500 by Timestamp desc",
}


def fetch():
    token = credential().get_token(SCOPE).token
    items = []
    for table, kql in QUERIES.items():
        body = json.dumps({"Query": kql.format(h=LOOKBACK_HOURS)}).encode()
        req = urllib.request.Request("https://graph.microsoft.com/v1.0/security/runHuntingQuery", data=body,
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            rows = json.load(r).get("results", [])
        for row in rows:
            row = {k: v for k, v in row.items() if not k.endswith("@odata.type")}
            items.append(({"time": row.get("Timestamp"), "tenantId": TENANT, "operationName": "Hunting", "category": f"AdvancedHunting-{table}",
                           "properties": row}, None))
    return items
