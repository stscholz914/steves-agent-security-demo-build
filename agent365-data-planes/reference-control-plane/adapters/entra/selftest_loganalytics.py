"""Self-test for the Log Analytics route of the Entra plane. No database, no tenant, no network:  python adapters/entra/selftest_loganalytics.py

Rows are written the way the Log Analytics query API returns them (the column names of the workspace tables; JSON text for dynamic and
string columns) and must come out of record() and the unchanged mapping the way the same event would from an Event Hub export.
"""
import datetime as dt
import io
import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
os.environ["RCP_ENTRA_SOURCE"] = "loganalytics"
os.environ["RCP_ENTRA_WORKSPACE_ID"] = "00000000-0000-0000-0000-000000000001"
os.environ["RCP_TENANT_ID"] = "11111111-1111-1111-1111-111111111111"

from adapters import common                       # noqa: E402
from adapters.entra import loganalytics as la     # noqa: E402
from adapters.entra import mapping                # noqa: E402

NOW = dt.datetime(2026, 11, 23, 20, 0, 0, tzinfo=dt.timezone.utc)
AGENT, BLUEPRINT, USER, SP = "aaaaaaaa-0000-0000-0000-000000000001", "bbbbbbbb-0000-0000-0000-000000000002", "cccccccc-0000-0000-0000-000000000003", "dddddddd-0000-0000-0000-000000000004"


def canon(table, row):
    return mapping.to_canonical(la.record(table, row), "rid", la.ts(row.get("IngestedAt")), NOW)


# --- names and values
assert la._camel("UserPrincipalName") == "userPrincipalName" and la._camel("AADTenantId") == "aadTenantId"
assert la._camel("IPAddress") == "ipAddress" and la._camel("Id") == "id" and la._camel("ResultType") == "resultType"
assert la._value('{"a":1}') == {"a": 1} and la._value('[1]') == [1] and la._value("plain") == "plain" and la._value("{not json") == "{not json"
assert la.enabled() and set(la.TABLES.values()) >= {"AuditLogs", "SignInLogs", "ServicePrincipalSignInLogs", "RiskyAgents", "AgentRiskEvents"}
print("names and values ok")

# --- an audit row: an agent identity is created (TargetResources arrives as text, as a string column would)
audit = {"TenantId": "WORKSPACE", "TimeGenerated": "2026-11-23T19:59:15.1234567Z", "OperationName": "Add service principal", "Category": "ApplicationManagement",
         "Result": "success", "ActivityDisplayName": "Add service principal", "ActivityDateTime": "2026-11-23T19:59:15.1234567Z", "CorrelationId": "corr-1",
         "AADTenantId": "11111111-1111-1111-1111-111111111111", "LoggedByService": "Core Directory", "Id": "audit-1", "SourceSystem": "Azure",
         "InitiatedBy": {"user": {"id": USER, "userPrincipalName": "admin@example.test"}},
         "TargetResources": json.dumps([{"id": AGENT, "displayName": "RCP Agent", "type": "ServicePrincipal", "agentType": "agenticAppInstance", "blueprintId": BLUEPRINT}]),
         "AdditionalDetails": None, "ResultReason": "", "IngestedAt": "2026-11-23T20:03:10.5Z"}
rec = la.record("AuditLogs", audit)
assert rec["category"] == "AuditLogs" and rec["operationName"] == "Add service principal" and rec["correlationId"] == "corr-1"
assert rec["tenantId"] == "11111111-1111-1111-1111-111111111111", "the Entra tenant is AADTenantId, not the workspace's TenantId"
assert rec["properties"]["category"] == "ApplicationManagement" and rec["properties"]["targetResources"][0]["agentType"] == "agenticAppInstance"
assert "TenantId" not in rec["properties"] and "tenantId" not in rec["properties"] and "additionalDetails" not in rec["properties"] and "resultReason" not in rec["properties"]
c = canon("AuditLogs", audit)
assert (c["is_agent"], c["agent_id"], c["blueprint_id"], c["agent_type"]) == (True, AGENT, BLUEPRINT, "agenticAppInstance"), c
assert (c["operation"], c["outcome"], c["actor"], c["source_table"], c["plane"]) == ("Add service principal", "success", "admin@example.test", "AuditLogs", "entra"), c
assert c["ids"]["targetIds"] == [AGENT] and c["event_time"] == dt.datetime(2026, 11, 23, 19, 59, 15, 123456, tzinfo=dt.timezone.utc), c
assert c["enqueued_time"] == dt.datetime(2026, 11, 23, 20, 3, 10, 500000, tzinfo=dt.timezone.utc) and c["latency_ms"] is not None
print("audit row ok:", c["summary"])

# --- a service principal sign-in by an agent identity: Agent is a STRING column here
sp = {"TimeGenerated": "2026-11-23T19:50:00Z", "OperationName": "Sign-in activity", "Category": "ServicePrincipalSignInLogs", "ResultType": "0",
      "CreatedDateTime": "2026-11-23T19:49:58Z", "ServicePrincipalId": AGENT, "ServicePrincipalName": "RCP Agent", "AppId": "app-1",
      "ResourceDisplayName": "Microsoft Graph", "Agent": json.dumps({"agentType": "agentIdentity", "parentAppId": BLUEPRINT}),
      "AADTenantId": "11111111-1111-1111-1111-111111111111", "IngestedAt": "2026-11-23T19:55:00Z", "IPAddress": "203.0.113.7"}
c = canon("AADServicePrincipalSignInLogs", sp)
assert (c["is_agent"], c["agent_id"], c["blueprint_id"], c["agent_type"], c["outcome"], c["resource"]) == (True, AGENT, BLUEPRINT, "agentIdentity", "success", "Microsoft Graph"), c
assert c["source_table"] == "ServicePrincipalSignInLogs" and c["actor"] == "RCP Agent"
print("agent identity sign-in ok:", c["summary"])

# --- a person's sign-in that failed: Agent is a dynamic column (an object), Status is an object
user = {"TimeGenerated": "2026-11-23T19:40:00Z", "OperationName": "Sign-in activity", "Category": "SignInLogs", "ResultType": "50126", "CreatedDateTime": "2026-11-23T19:40:00Z",
        "UserPrincipalName": "person@example.test", "UserId": USER, "AppDisplayName": "Azure Portal", "ResourceDisplayName": "Azure Resource Manager", "AppId": "app-2",
        "Agent": {"agentType": "notAgentic"}, "Status": {"errorCode": 50126, "failureReason": "Invalid username or password"}, "IngestedAt": "2026-11-23T19:46:00Z"}
c = canon("SigninLogs", user)
assert (c["is_agent"], c["agent_id"], c["outcome"], c["actor"], c["user_id"]) == (False, None, "failure", "person@example.test", USER), c
assert c["source_table"] == "SignInLogs"
print("person sign-in ok:", c["summary"])

# --- the agent risk tables
risky = {"TimeGenerated": "2026-11-23T19:30:00Z", "OperationName": "Risky agent", "Id": AGENT, "AgentDisplayName": "RCP Agent", "RiskLevel": "high", "RiskState": "atRisk", "IngestedAt": "2026-11-23T19:36:00Z"}
c = canon("AADRiskyAgents", risky)
assert (c["is_agent"], c["agent_id"], c["action"], c["outcome"], c["source_table"]) == (True, AGENT, "risk", "high", "RiskyAgents"), c
event = {"TimeGenerated": "2026-11-23T19:31:00Z", "OperationName": "Agent risk event", "Id": "risk-event-9", "AgentId": AGENT, "RiskLevel": "medium", "RiskEventType": "anomalousToken", "IngestedAt": "2026-11-23T19:37:00Z"}
c = canon("AADAgentRiskEvents", event)
assert (c["agent_id"], c["source_table"], c["outcome"]) == (AGENT, "AgentRiskEvents", "medium"), "the agent, not the risk event, is the agent_id: " + str(c)
print("agent risk rows ok")

# --- polling: new rows once, an overlap that does not store twice, a capped batch that continues, a missing table, a refused table
class Tok:
    token = "t"
class Cred:
    def get_token(self, scope):
        assert scope == "https://api.loganalytics.io/.default", scope
        return Tok()
common.credential = lambda: Cred()
calls = []
def ago(minutes):
    """An ingestion time that many minutes before now, as the API writes it. The reader's overlap is measured against the real clock."""
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
def result(rows):
    cols = sorted({k for r in rows for k in r})
    return {"tables": [{"name": "PrimaryResult", "columns": [{"name": c, "type": "string"} for c in cols], "rows": [[r.get(c) for c in cols] for r in rows]}]}
def http_error(code, message):
    return urllib.error.HTTPError("https://x", code, "err", {}, io.BytesIO(json.dumps({"error": {"message": message}}).encode()))
row1 = dict(audit, IngestedAt=ago(3))
mode = {"audit": [row1], "risky_missing": True, "refuse": None}
def fake_query(kql, timespan, token):
    table = kql.split(" ", 1)[0]
    calls.append((table, kql, timespan))
    if mode["refuse"] == table:
        raise http_error(403, "Insufficient access")
    if table == "AADRiskyAgents" and mode["risky_missing"]:
        raise http_error(400, "Failed to resolve table or column expression named 'AADRiskyAgents'")
    return result(mode["audit"] if table == "AuditLogs" else [])
la._query = fake_query

first = la.fetch()
assert len(first) == 1 and first[0][0]["category"] == "AuditLogs" and first[0][1] == la.ts(row1["IngestedAt"]), first
assert la.STATUS["perTable"]["AADRiskyAgents"] == "no such table in this workspace" and len(calls) == len(la.TABLES)
assert all("ingestion_time() >" in k and "take 5000" in k and t == "P2D" for _, k, t in calls), calls[0]
now = dt.datetime.now(dt.timezone.utc)
assert now - la.OVERLAP - dt.timedelta(seconds=30) < la._since["AuditLogs"] < now - la.OVERLAP + dt.timedelta(seconds=5), "a poll rewinds by the overlap"
second = la.fetch()
assert second == [], "the same row read again in the overlap is not stored twice"
row2 = dict(audit, Id="audit-2", IngestedAt=ago(1))
mode["audit"] = [row1, row2]
third = la.fetch()
assert len(third) == 1 and third[0][0]["properties"]["id"] == "audit-2", third
print("polling ok: new rows once, overlap skipped, missing table tolerated")

la.BATCH = 2
la._seen.clear()
mode["audit"] = [dict(audit, Id="a", IngestedAt=ago(2)), dict(audit, Id="b", IngestedAt=ago(1))]
capped = la.fetch()
assert len(capped) == 2 and la._since["AuditLogs"] == la.ts(mode["audit"][1]["IngestedAt"]), "a capped batch continues from its newest row: " + str(la._since["AuditLogs"])
la.BATCH = 5000
print("capped batch ok")

mode["audit"], mode["refuse"] = [], "AuditLogs"
try:
    la.fetch()
    raise SystemExit("a refused table with nothing else delivered must raise")
except Exception as e:
    assert "Log Analytics Reader" in str(e) and "403" in str(e), str(e)
mode["refuse"] = None
print("refused table reported, with the role to grant")
print("ALL TESTS PASSED")
