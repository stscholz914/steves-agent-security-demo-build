"""Entra record -> canonical envelope.

Input is one record from the Entra diagnostic setting as it arrives on the Event Hub (the `records[]` item), or the same record built from a
Log Analytics row (adapters/entra/loganalytics.py). Output is a
dict whose keys are the columns of canonical_event, or None for a record that carries nothing to store. The mapping is
tolerant: field locations differ between the audit and sign-in categories, and the agent fields are documented at
https://learn.microsoft.com/entra/agent-id/sign-in-audit-logs-agents. Anything unexpected stays visible in the raw store.
"""
import datetime as dt
import re

SIGNIN_CATEGORIES = {"SignInLogs", "NonInteractiveUserSignInLogs", "ServicePrincipalSignInLogs", "ManagedIdentitySignInLogs"}


def ts(value):
    """Parse a timestamp with 1 to 7 fractional digits. Returns an aware UTC datetime or None."""
    if not value or not isinstance(value, str):
        return None
    s = re.sub(r"(\.\d{6})\d+", r"\1", value.strip()).replace("Z", "+00:00")
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _agentic(agent_type):
    return bool(agent_type) and agent_type != "notAgentic"


def _first(*vals):
    for v in vals:
        if v:
            return v
    return None


def map_audit(r, p):
    targets = p.get("targetResources") or []
    initiated = p.get("initiatedBy") or {}
    app = initiated.get("app") or {}
    user = initiated.get("user") or {}
    # An agent can be the target of the change, the actor, or both. The agent type on the target wins.
    t_agent = next((t for t in targets if _agentic(t.get("agentType"))), None)
    agent_type = _first(t_agent and t_agent.get("agentType"), app.get("agentType") if _agentic(app.get("agentType")) else None,
                        user.get("agentType") if _agentic(user.get("agentType")) else None, p.get("agentType"))
    is_agent = _agentic(agent_type)
    agent_id = None
    if t_agent:
        agent_id = t_agent.get("id")
    elif _agentic(app.get("agentType")):
        agent_id = app.get("servicePrincipalId")
    elif _agentic(user.get("agentType")):
        agent_id = user.get("id")
    blueprint = _first(t_agent and t_agent.get("blueprintId"), app.get("blueprintId"))
    target = targets[0] if targets else {}
    op = r.get("operationName") or p.get("activityDisplayName")
    resource = target.get("displayName") or target.get("id")
    return {
        "event_time": ts(p.get("activityDateTime")) or ts(r.get("time")),
        "action": "audit", "operation": op, "outcome": (p.get("result") or "").lower() or None,
        "agent_id": agent_id, "blueprint_id": blueprint, "agent_type": agent_type, "is_agent": is_agent,
        "user_id": user.get("id"), "actor": _first(user.get("userPrincipalName"), app.get("displayName"), r.get("identity")),
        "resource": resource, "summary": f"{op}: {resource}".strip(": ") if resource else op,
        # The object IDs the change was made to, so a removal can be matched to an agent (names are not unique).
        "ids": {"targetIds": [t.get("id") for t in targets if t.get("id")]},
    }


def map_signin(r, p):
    agent = p.get("agent") or {}
    agent_type = agent.get("agentType")
    is_agent = _agentic(agent_type)
    err = (p.get("status") or {}).get("errorCode")
    ok = str(r.get("resultType", err if err is not None else 0)) in ("0", "")
    subject = _first(p.get("userPrincipalName"), p.get("servicePrincipalName"), p.get("appDisplayName"))
    agent_id = None
    if is_agent:
        agent_id = _first(p.get("servicePrincipalId"), agent.get("agentId"), p.get("appId"))
    resource = p.get("resourceDisplayName")
    return {
        "event_time": ts(p.get("createdDateTime")) or ts(r.get("time")),
        "action": "sign-in", "operation": r.get("operationName") or "Sign-in activity", "outcome": "success" if ok else "failure",
        "agent_id": agent_id,
        # An agent identity points at its blueprint through agent.parentAppId. A blueprint principal IS the blueprint: its appId.
        "blueprint_id": (p.get("appId") if agent_type == "agentIdentityBlueprintPrincipal" else
                         _first(agent.get("parentAppId"), agent.get("blueprintId"), agent.get("agentBlueprintId"))) if is_agent else None,
        "agent_type": agent_type, "is_agent": is_agent,
        "user_id": p.get("userId") or None, "actor": subject, "resource": resource,
        "summary": f"{p.get('appDisplayName') or subject} to {resource}" if resource else (p.get("appDisplayName") or subject),
    }


def map_gsa(r, p):
    """Global Secure Access traffic log (category NetworkAccessTrafficLogs). One record per connection or MCP call. The agent
    fields (IsAgentic, AgentTypeName, McpPrimitiveName) are filled for traffic the client recognised as an AI agent. The user and
    device IDs are the join keys for local agents, which have no Entra agent identity."""
    tool = p.get("McpPrimitiveName") or None
    agentic = str(p.get("IsAgentic") or "").lower() == "true"
    action = (p.get("Action") or "").lower() or None
    user = p.get("UserId") or None
    return {
        "event_time": ts(r.get("time")), "action": "mcp-call" if tool else "traffic",
        "operation": tool or p.get("TrafficType") or "traffic", "outcome": action, "agent_id": None, "blueprint_id": None,
        "agent_type": p.get("AgentTypeName") or None, "is_agent": agentic or bool(tool),
        "user_id": user if user and re.match(r"^[0-9a-f-]{36}$", user, re.I) else None,
        "actor": p.get("ProcessName") or None, "resource": tool or p.get("DestinationUrl") or p.get("CloudAppName") or None,
        "summary": (f"MCP {action or '?'}: {tool}" + (f" ({p.get('PolicyRuleName') or p.get('PolicyName')})" if (p.get("PolicyRuleName") or p.get("PolicyName")) else "")
                    if tool else f"GSA {p.get('TrafficType') or 'traffic'} {action or ''} {p.get('ProcessName') or ''}".strip()),
        "conversation_id": p.get("AgenticSessionId") or None,
        "ids": {"transactionId": p.get("TransactionId"), "connectionId": p.get("ConnectionId"), "deviceId": p.get("DeviceId"),
                "process": p.get("ProcessName"), "policy": p.get("PolicyName"), "rule": p.get("PolicyRuleName") or p.get("RuleName"),
                "agentType": p.get("AgentTypeName"), "agentName": p.get("AIAgentName") or None, "trafficType": p.get("TrafficType")},
    }


def map_other(r, p):
    cat = r.get("category") or ""
    return {
        "event_time": ts(r.get("time")), "action": "risk" if "risk" in cat.lower() else "other",
        "operation": r.get("operationName") or cat or None,
        "outcome": p.get("riskLevel") or p.get("result"),
        # AgentRiskEvents: Id is the risk event and AgentId the agent. RiskyAgents: Id is the agent and there is no AgentId.
        "agent_id": _first(p.get("agentId"), p.get("id")) if "agent" in cat.lower() else None,
        "blueprint_id": None, "agent_type": None, "is_agent": "agent" in cat.lower(), "user_id": None, "actor": r.get("identity"),
        "resource": None, "summary": (f"{cat}: {p.get('riskEventType') or p.get('riskDetail') or ''}".strip(": ") if cat else None),
    }


def to_canonical(r, raw_id, enqueued_time, ingest_time):
    """Return the canonical row for one Entra record, or None."""
    if not isinstance(r, dict):
        return None
    p = r.get("properties") or {}
    cat = r.get("category") or ""
    if cat == "AuditLogs":
        c = map_audit(r, p)
    elif cat in SIGNIN_CATEGORIES:
        c = map_signin(r, p)
    elif cat == "NetworkAccessTrafficLogs":
        c = map_gsa(r, p)
    else:
        c = map_other(r, p)
    event_time = c["event_time"]
    source_time = ts(r.get("time"))
    latency = int((ingest_time - event_time).total_seconds() * 1000) if event_time else None
    risk = p.get("riskLevelAggregated")
    c.update({
        "event_id": raw_id, "plane": "entra", "source_table": cat or "unknown", "source_time": source_time,
        "enqueued_time": enqueued_time, "ingest_time": ingest_time, "latency_ms": latency,
        "tenant_id": r.get("tenantId") or p.get("tenantId"),
        "conversation_id": None, "invocation_id": None,
        "correlation_id": r.get("correlationId") or p.get("correlationId"),
        "severity": risk if risk not in (None, "none") else None,
        "label": None, "raw_ref": raw_id,
    })
    return c
