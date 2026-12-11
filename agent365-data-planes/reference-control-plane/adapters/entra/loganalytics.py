"""Entra logs read from a Log Analytics workspace: an alternative to the Event Hub route.

An Entra diagnostic setting can write to an Event Hub (the default route) or to a Log Analytics workspace. This reader takes the rows
that reached the workspace since its last poll and turns each one into the record an Event Hub export would have carried, so
adapters/entra/mapping.py is the same for both routes. It was built on the wrong belief that a policy had made the Event Hub route
impossible; it works, and stays as an option (FINDINGS.md, "A second tenant").

  - RCP_ENTRA_SOURCE=loganalytics and RCP_ENTRA_WORKSPACE_ID (the workspace's customer ID, a GUID) switch it on. main.bicep sets both
    from EntraSource in config.ps1 and gives the app Log Analytics Reader on the workspace.
  - It reads by ingestion time, not event time: a row can reach the workspace long after the event, and reading by event time would
    miss it. The last ten minutes are read again on every poll because a row becomes queryable a little after it is stamped. A row
    already seen is skipped here, and the raw store ignores one it already holds.
  - One query per table. A union renames a column that has different types in different tables (Agent is dynamic in SigninLogs and a
    string in the other sign-in tables), and one table that does not exist (a cloud without the agent tables) must not stop the rest.
  - A workspace column becomes a property named like the Event Hub record's: the first letter, or the leading capitals, lower-cased
    (UserPrincipalName becomes userPrincipalName, AADTenantId becomes aadTenantId). A column that holds JSON text becomes the object.
  - TenantId in these tables is the WORKSPACE's ID. The Entra tenant is AADTenantId.
"""
import datetime as dt
import hashlib
import json
import math
import os
import re
import urllib.error
import urllib.request

from adapters import common
from adapters.entra.mapping import ts

SOURCE = os.environ.get("RCP_ENTRA_SOURCE", "eventhub").strip().lower()
WORKSPACE = os.environ.get("RCP_ENTRA_WORKSPACE_ID", "").strip()
INTERVAL = int(os.environ.get("RCP_ENTRA_POLL_SECONDS", "120"))
LOOKBACK_HOURS = int(os.environ.get("RCP_ENTRA_LOOKBACK_HOURS", "24"))
BATCH = int(os.environ.get("RCP_ENTRA_BATCH", "5000"))
OVERLAP = dt.timedelta(minutes=10)
TENANT = os.environ.get("RCP_TENANT_ID", "")
API = "https://api.loganalytics.io"

# Workspace table -> the category name an Event Hub export gives the record, which is what the mapping looks at.
TABLES = {
    "AuditLogs": "AuditLogs",
    "SigninLogs": "SignInLogs",
    "AADNonInteractiveUserSignInLogs": "NonInteractiveUserSignInLogs",
    "AADServicePrincipalSignInLogs": "ServicePrincipalSignInLogs",
    "AADManagedIdentitySignInLogs": "ManagedIdentitySignInLogs",
    "AADRiskyAgents": "RiskyAgents",
    "AADAgentRiskEvents": "AgentRiskEvents",
}
# Columns an Event Hub record carries at the top level (under these names). Every other column goes under `properties`.
TOP = {"OperationName": "operationName", "OperationVersion": "operationVersion", "ResultType": "resultType", "ResultSignature": "resultSignature",
       "ResultDescription": "resultDescription", "DurationMs": "durationMs", "CorrelationId": "correlationId", "Identity": "identity",
       "Level": "level", "Location": "location", "ResourceId": "resourceId"}
# Columns of the workspace itself, not of the Entra record.
OWN = {"TenantId", "SourceSystem", "Type", "TimeGenerated", "IngestedAt", "_BilledSize", "_IsBillable", "_ResourceId"}

_since = {}
_seen = {}
STATUS = {"workspace": WORKSPACE, "lastPoll": None, "error": None, "rows": 0, "perTable": {}}


def enabled():
    return SOURCE == "loganalytics" and bool(WORKSPACE)


def _camel(name):
    """UserPrincipalName -> userPrincipalName, AADTenantId -> aadTenantId, IPAddress -> ipAddress."""
    m = re.match(r"^([A-Z]+)(?=[A-Z][a-z])", name)
    return (m.group(1).lower() + name[len(m.group(1)):]) if m else name[:1].lower() + name[1:]


def _value(v):
    """A column value as the Event Hub record would hold it: JSON text becomes the object it holds."""
    if isinstance(v, str) and v[:1] in ("{", "["):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def record(table, row):
    """One workspace row as the record an Event Hub export would have carried (the shape adapters/entra/mapping.py reads)."""
    r = {"time": row.get("TimeGenerated"), "category": TABLES.get(table, table), "tenantId": row.get("AADTenantId") or TENANT or None,
         "_via": "loganalytics", "_table": table}
    props = {}
    for col, val in row.items():
        if col in OWN or val is None or val == "":
            continue
        if col in TOP:
            r[TOP[col]] = _value(val)
        else:
            props[_camel(col)] = _value(val)
    r["properties"] = props
    return r


def _kql(table, since):
    return (f"{table} | where ingestion_time() > datetime({since:%Y-%m-%dT%H:%M:%S.%f}Z) | extend IngestedAt = ingestion_time() "
            f"| order by IngestedAt asc | take {BATCH}")


def _query(kql, timespan, token):
    req = urllib.request.Request(f"{API}/v1/workspaces/{WORKSPACE}/query", data=json.dumps({"query": kql, "timespan": timespan}).encode(),
                                 method="POST", headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def _rows(result):
    tables = (result or {}).get("tables") or []
    if not tables:
        return []
    cols = [c["name"] for c in tables[0]["columns"]]
    return [dict(zip(cols, r)) for r in tables[0]["rows"]]


def _error_text(e):
    body = ""
    try:
        body = e.read().decode("utf-8", "replace")
        body = json.loads(body).get("error", {}).get("message", body)
    except Exception:
        pass
    return f"HTTP {e.code}: {str(body)[:200]}"


def fetch():
    """Returns [(record, ingestion time)] for the rows that reached the workspace since the last poll."""
    token = common.credential().get_token(API + "/.default").token
    started = dt.datetime.now(dt.timezone.utc)
    timespan = f"P{max(2, math.ceil(LOOKBACK_HOURS / 24) + 1)}D"
    items, errors = [], []
    for table in TABLES:
        since = _since.get(table) or (started - dt.timedelta(hours=LOOKBACK_HOURS))
        try:
            rows = _rows(_query(_kql(table, since), timespan, token))
        except urllib.error.HTTPError as e:
            text = _error_text(e)
            if e.code == 400 and re.search(r"Failed to resolve (table|entity)|could not be resolved", text, re.I):
                STATUS["perTable"][table] = "no such table in this workspace"      # for example the agent tables in a cloud without them
                continue
            errors.append(f"{table}: {text}" + (" (the app needs Log Analytics Reader on the workspace)" if e.code == 403 else ""))
            continue
        newest, got = since, 0
        for row in rows:
            ing = ts(row.get("IngestedAt"))
            if ing and ing > newest:
                newest = ing
            key = hashlib.sha1(json.dumps(row, sort_keys=True, default=str).encode()).hexdigest()
            if key in _seen:
                continue
            _seen[key] = ing or since
            items.append((record(table, row), ing))
            got += 1
        # A capped batch continues from its newest row; otherwise rewind by the overlap so a row that became queryable late is still found.
        # (More than BATCH rows with the same ingestion time would stall a capped table; at this volume that does not happen.)
        _since[table] = newest if len(rows) >= BATCH else started - OVERLAP
        STATUS["perTable"][table] = f"ok, {got} new"
    cutoff = min(_since.values(), default=started) - dt.timedelta(minutes=1)
    for k in [k for k, t in _seen.items() if t < cutoff]:
        del _seen[k]
    STATUS.update(lastPoll=started.isoformat(), rows=STATUS["rows"] + len(items), error="; ".join(errors) or None)
    if errors and not items:
        raise RuntimeError("; ".join(errors)[:300])
    return items
