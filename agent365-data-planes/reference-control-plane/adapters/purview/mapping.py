"""Purview audit record -> canonical envelope (plane: compliance).

Source: Office 365 Management Activity API (Audit.General and DLP.All). The feed is tenant-wide; the poller keeps the
records for the agents in scope. Records with Workload = Agent365 carry the agent's own fields (AgentId, AgentBlueprintId,
TraceId, OpId, ParentId, SessionIdentity, ToolName), so the same invocation can be followed through the audit feed.
"""
import json

from adapters.entra.mapping import ts
from adapters.execution.mapping import GUID


def _s(v):
    return v if isinstance(v, str) else (json.dumps(v, default=str) if v not in (None, "") else None)


def _message_ids(event):
    """The message IDs a Copilot interaction audit record names: Messages[].Id (the documentation spells it Id and ID) and MessageIds."""
    ids = [m.get("Id") or m.get("ID") for m in event.get("Messages") or [] if isinstance(m, dict)]
    ids += [m for m in event.get("MessageIds") or [] if isinstance(m, str)]
    return [str(i) for i in ids if i] or None


def redact(r):
    from adapters.copilot import mapping as copilot
    return copilot.redact(r)


def to_canonical(r, raw_id, enqueued_time, ingest_time):
    if r.get("_source") in ("copilotInteraction", "copilotStudioTranscript"):
        from adapters.copilot import mapping as copilot
        return copilot.to_canonical(r, raw_id, enqueued_time, ingest_time)
    workload = r.get("Workload") or "unknown"
    a365 = workload == "Agent365"
    operation = r.get("Operation") or ""
    event_time = ts(r.get("CreationTime"))
    agent_id = r.get("AgentId") if GUID.match(str(r.get("AgentId") or "")) else None
    blueprint = r.get("AgentBlueprintId") if GUID.match(str(r.get("AgentBlueprintId") or "")) else None
    user = r.get("UserId") or r.get("UserKey")
    resource = r.get("ToolName") or r.get("ObjectId")
    copilot_event = r.get("CopilotEventData") if isinstance(r.get("CopilotEventData"), dict) else {}
    # A Copilot interaction audit record has no session ID. Its conversation is what the record names, so the prompt records from the
    # other two sources can be linked to it. A Copilot Studio agent's record carries both ThreadId (the Teams chat, 19:...@thread.v2) and
    # ConversationId (the channel conversation the agent sees, a:...); the transcript is named after the second. Microsoft 365 Copilot
    # names only the thread, which is the export API's sessionId.
    studio = r.get("AgentPlatform") == "CopilotStudio" or copilot_event.get("PlatformAgentType") == "CopilotStudio"
    conversation = _s(r.get("SessionIdentity")) or (copilot_event.get("ConversationId") if studio else copilot_event.get("ThreadId") or copilot_event.get("ConversationId"))
    return {
        "event_id": raw_id, "plane": "compliance", "source_table": workload, "event_time": event_time, "source_time": event_time,
        "enqueued_time": enqueued_time, "ingest_time": ingest_time,
        "latency_ms": int((ingest_time - event_time).total_seconds() * 1000) if event_time else None,
        "tenant_id": r.get("OrganizationId"), "agent_id": agent_id, "blueprint_id": blueprint, "agent_type": None,
        "user_id": r.get("UserId") if GUID.match(str(r.get("UserId") or "")) else None,
        "conversation_id": conversation, "invocation_id": r.get("TraceId"), "correlation_id": r.get("CorrelationId") or r.get("TraceId"),
        "resource": _s(resource), "action": "audit", "operation": operation,
        "outcome": (str(r.get("ResultStatus") or r.get("ErrorCode") or "")).lower() or None, "severity": None, "label": None,
        "actor": user if isinstance(user, str) and "@" in user else r.get("AgentName") or agent_id,
        "summary": f"{workload}: {operation} {resource or ''}".strip()[:200],
        "is_agent": a365 or "agent" in operation.lower(), "raw_ref": raw_id,
        "ids": {"recordId": r.get("Id"), "recordType": r.get("RecordType"), "opId": r.get("OpId"), "parentId": r.get("ParentId"),
                "agentPlatform": r.get("AgentPlatform"),
                **({"appHost": copilot_event.get("AppHost"), "threadId": copilot_event.get("ThreadId"), "conversationId": copilot_event.get("ConversationId"),
                    "messageIds": _message_ids(copilot_event), "appIdentity": r.get("AppIdentity"), "agentName": r.get("AgentName"),
                    "userUpn": r.get("UserId") if "@" in str(r.get("UserId") or "") else None} if copilot_event else {})},
    }
