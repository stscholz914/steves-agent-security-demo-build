"""Agent execution telemetry -> canonical envelope (plane: execution).

Source: Application Insights (workspace-based) rows exported by Log Analytics to the Event Hub. The Agent 365 SDK emits
OpenTelemetry spans (invoke_agent, execute_tool, inference) to Azure Monitor alongside the Agent 365 backend. In the
exported tables a span is an AppDependencies or AppRequests row: TimeGenerated, Name, Id (span), OperationId (trace),
ParentId, Success, DurationMs, and the span attributes in Properties. The attribute names are searched, not assumed, because
SDK versions differ (gen_ai.* and microsoft.* families).
"""
import json
import os
import re

from adapters.entra.mapping import ts

AGENT_ID_KEY = re.compile(r"(^|[._])agent[._]?(id|instance[._]?id)$", re.I)
BLUEPRINT_KEY = re.compile(r"blueprint", re.I)
SESSION_KEYS = ("gen_ai.conversation.id", "microsoft.session.id", "session.id", "conversation.id", "gen_ai.session.id")
GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
TABLES = {"AppDependencies", "AppRequests", "AppTraces", "AppExceptions"}
# Span attributes that carry what people typed or what the agent answered or passed to a tool. They stay out of both stores
# unless RCP_STORE_CONTENT=true (a decision for the data owner, see the design's content minimization section).
CONTENT_KEY = re.compile(r"messages|instructions|\.arguments|\.result|tool\.call", re.I)


def redact(r):
    """Return the record without content attributes, and note which keys were removed. Identifiers and timings are kept."""
    if os.environ.get("RCP_STORE_CONTENT", "false").lower() == "true":
        return r
    p = props_of(r)
    removed = sorted(k for k in p if CONTENT_KEY.search(k))
    if not removed:
        return r
    out = dict(r)
    out["Properties" if "Properties" in r else "properties"] = {k: v for k, v in p.items() if k not in removed}
    out["_redactedKeys"] = removed
    return out


def props_of(r):
    p = r.get("Properties") if "Properties" in r else r.get("properties")
    if isinstance(p, str):
        try:
            p = json.loads(p)
        except ValueError:
            p = {}
    return p if isinstance(p, dict) else {}


def find_key(props, pattern, guid_only=False):
    for k, v in props.items():
        if pattern.search(k) and isinstance(v, str) and v and (not guid_only or GUID.match(v)):
            return v
    return None


def to_canonical(r, raw_id, enqueued_time, ingest_time):
    table = r.get("Type") or r.get("_TableName") or r.get("category") or "AppDependencies"
    if table not in TABLES:
        return None
    props = props_of(r)
    name = r.get("Name") or r.get("Message") or ""
    gen_op = props.get("gen_ai.operation.name")
    is_span = bool(gen_op) or name.startswith(("invoke_agent", "execute_tool", "chat", "inference")) or any(k.startswith("gen_ai.") for k in props)
    operation = gen_op or (name.split(" ")[0] if name else table)
    tool = props.get("gen_ai.tool.name") or (name.split(" ", 1)[1] if name.startswith("execute_tool ") else None)
    agent_id = find_key(props, AGENT_ID_KEY, guid_only=True)
    blueprint = find_key(props, BLUEPRINT_KEY, guid_only=True)
    session = next((props[k] for k in SESSION_KEYS if props.get(k)), None)
    # The Prompt tag: this record carries what a person typed. The text itself is only kept when RCP_STORE_CONTENT=true.
    has_prompt = "gen_ai.input.messages" in props or any(k.startswith("gen_ai.input") for k in r.get("_redactedKeys") or [])
    prompt_stored = "gen_ai.input.messages" in props
    event_time = ts(r.get("TimeGenerated") or r.get("timestamp") or r.get("time"))
    success = r.get("Success")
    outcome = None if success in (None, "") else ("success" if str(success).lower() in ("true", "1") else "failure")
    return {
        "event_id": raw_id, "plane": "execution", "source_table": table, "event_time": event_time, "source_time": event_time,
        "enqueued_time": enqueued_time, "ingest_time": ingest_time,
        "latency_ms": int((ingest_time - event_time).total_seconds() * 1000) if event_time else None,
        "tenant_id": props.get("microsoft.tenant.id") or props.get("tenant.id"), "agent_id": agent_id, "blueprint_id": blueprint,
        "agent_type": None, "user_id": props.get("microsoft.user.id") or props.get("user.id"), "conversation_id": session,
        "invocation_id": r.get("OperationId"), "correlation_id": r.get("OperationId"), "resource": tool or r.get("Target"),
        "action": "span" if table in ("AppDependencies", "AppRequests") else "log", "operation": operation, "outcome": outcome,
        "severity": None, "label": None, "actor": r.get("AppRoleName") or props.get("gen_ai.agent.name"),
        "summary": f"{table}: {name}"[:200], "is_agent": is_span, "raw_ref": raw_id,
        "ids": {"spanId": r.get("Id"), "parentSpanId": r.get("ParentId"), "durationMs": r.get("DurationMs"),
                "agentName": props.get("gen_ai.agent.name"), "model": props.get("gen_ai.request.model"),
                # Set by the scripted transactions (Stage D): the label, and the correlation ID sent on the agent's token request.
                "txId": props.get("rcp.tx.id"), "tokenCorrelationId": props.get("rcp.token.correlation_id"),
                "hasPrompt": has_prompt or None, "promptStored": prompt_stored if has_prompt else None},
    }
