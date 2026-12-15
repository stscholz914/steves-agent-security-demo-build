"""Registry record -> canonical envelope (plane: inventory).

Two sources are read by the poller and tagged with `_source`:
  agentIdentity : Microsoft Entra agent identities (Graph, servicePrincipals/microsoft.graph.agentIdentity)
  agentPackage  : the Copilot package catalog, the read path for the Agent 365 registry (Graph, copilot/admin/catalog/packages)
A record is a snapshot. A change in state (enabled, blocked, owner) is a different record, so the history is kept.
"""
from adapters.entra.mapping import ts


def _people(v):
    """Owners or sponsors as a list, None when the poller was not allowed to read them (so an error is not mistaken for 'no owner')."""
    return v if isinstance(v, list) else None


def to_canonical(r, raw_id, enqueued_time, ingest_time):
    src = r.get("_source")
    base = {"event_id": raw_id, "plane": "inventory", "source_table": src or "unknown", "source_time": None, "enqueued_time": enqueued_time,
            "ingest_time": ingest_time, "latency_ms": None, "tenant_id": None, "user_id": None, "conversation_id": None,
            "invocation_id": None, "correlation_id": None, "severity": None, "label": None, "actor": None, "raw_ref": raw_id,
            "action": "register", "is_agent": True}
    if src == "agentIdentity":
        base.update(event_time=ts(r.get("createdDateTime")), source_table="agentIdentity", agent_id=r.get("id"),
                    blueprint_id=r.get("agentIdentityBlueprintId"), agent_type="agenticAppInstance", operation="agent identity",
                    outcome="enabled" if r.get("accountEnabled") else "disabled", resource=r.get("displayName"),
                    summary=f"Agent identity {r.get('displayName')}",
                    ids={"appId": r.get("appId"), "owners": _people(r.get("_owners")), "sponsors": _people(r.get("_sponsors"))})
    elif src == "agentPackage":
        owners = [o.get("resourceId") for o in (r.get("owners") or []) if isinstance(o, dict)]
        base.update(event_time=ts(r.get("createdDateTime")), source_table="agentPackage", agent_id=r.get("agentIdentityId"),
                    blueprint_id=None, agent_type=None, operation="agent package",
                    outcome="blocked" if r.get("isBlocked") else (r.get("requestStatus") or "available"), resource=r.get("displayName"),
                    summary=f"Agent package {r.get('displayName')} ({r.get('platform') or r.get('type')})",
                    ids={"packageId": r.get("id"), "platform": r.get("platform"), "type": r.get("type"), "owners": owners or None,
                         "appId": r.get("appId")})
    else:
        return None
    return base
