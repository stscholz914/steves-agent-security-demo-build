"""Defender XDR streaming record -> canonical envelope (plane: security).

A streaming record looks like {"time", "tenantId", "operationName", "category": "AdvancedHunting-<Table>", "properties": {<columns>}}.
The device and email tables are high volume and say nothing about agents, so they are skipped here (they stay on the Event
Hub and in the viewer). What is kept: alerts and their evidence, behaviors, antivirus detections, and the agent inventory
table, which links an agent to its Entra identity (EntraAgentID, EntraBlueprintID).
"""
import json
import re

from adapters.entra.mapping import ts

AGENTISH = re.compile(r"prompt|agent|aimcp|\bmcp\b|jailbreak", re.I)
GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
INVENTORY_TABLES = {"AgentsInfo", "AIAgentsInfo"}
KEPT = {"AlertInfo", "AlertEvidence", "BehaviorInfo", "BehaviorEntities", "DeviceEvents"} | INVENTORY_TABLES


def _json(value):
    if isinstance(value, dict):
        return value
    try:
        out = json.loads(value or "{}")
        return out if isinstance(out, dict) else {}
    except (TypeError, ValueError):
        return {}


def _guid(value):
    return value if isinstance(value, str) and GUID.match(value) else None


def to_canonical(r, raw_id, enqueued_time, ingest_time):
    p = r.get("properties") or {}
    table = (r.get("category") or "").replace("AdvancedHunting-", "") or "unknown"
    if table not in KEPT:
        return None
    event_time = ts(p.get("Timestamp")) or ts(r.get("time"))
    c = {"event_id": raw_id, "plane": "security", "source_table": table, "event_time": event_time, "source_time": ts(r.get("time")),
         "enqueued_time": enqueued_time, "ingest_time": ingest_time, "tenant_id": r.get("tenantId") or p.get("TenantId"),
         "agent_id": None, "blueprint_id": None, "agent_type": None, "user_id": None, "conversation_id": None, "invocation_id": None,
         "correlation_id": p.get("AlertId"), "resource": None, "action": None, "operation": None, "outcome": None, "severity": None,
         "label": None, "actor": None, "summary": None, "is_agent": False, "raw_ref": raw_id, "ids": {}}
    if table == "AlertInfo":
        title = p.get("Title") or ""
        c.update(action="alert", operation=title, severity=p.get("Severity"), resource=p.get("ServiceSource"),
                 is_agent=bool(AGENTISH.search(title)), summary=f"Alert: {title}",
                 ids={"alertId": p.get("AlertId"), "category": p.get("Category"), "detectionSource": p.get("DetectionSource")})
    elif table == "AlertEvidence":
        title, entity = p.get("Title") or "", p.get("EntityType") or ""
        extra = _json(p.get("AdditionalFields"))
        is_agent = entity.lower() in ("aiagent", "agent") or bool(AGENTISH.search(title))
        c.update(action="alert-evidence", operation=title, resource=entity, actor=p.get("DeviceName") or p.get("AccountUpn"),
                 user_id=_guid(p.get("AccountObjectId")), is_agent=is_agent, summary=f"{entity} evidence: {title}",
                 ids={"alertId": p.get("AlertId"), "deviceId": p.get("DeviceId"), "deviceName": p.get("DeviceName"), "entityType": entity,
                      "evidenceRole": p.get("EvidenceRole"),
                      "aiAgent": {k: extra.get(k) for k in ("AgentId", "Name", "Vendor", "AgentType", "HostingPlatform") if extra.get(k)} or None})
    elif table in ("BehaviorInfo", "BehaviorEntities"):
        action = p.get("ActionType") or table
        c.update(action="behavior", operation=action, resource=p.get("EntityType") or p.get("ServiceSource"),
                 is_agent=bool(AGENTISH.search(json.dumps(p, default=str))), summary=f"{table}: {action}",
                 ids={"behaviorId": p.get("BehaviorId")}, correlation_id=p.get("BehaviorId"))
    elif table in INVENTORY_TABLES:
        # The agent inventory. EntraAgentID is the join key to the Entra sign-ins and the registry.
        name = p.get("Name") or ""
        c.update(action="inventory", operation="agent inventory", agent_id=_guid(p.get("EntraAgentID")), blueprint_id=_guid(p.get("EntraBlueprintID")),
                 actor=name, resource=p.get("Platform"), outcome=(p.get("LifecycleStatus") or "").lower() or None, is_agent=True,
                 summary=f"Agent inventory: {name} ({p.get('Platform')})", correlation_id=None,
                 ids={"agentsInfoId": p.get("AgentId"), "sourceAgentId": p.get("SourceAgentId"), "observabilityId": p.get("ObservabilityID") or None,
                      "platform": p.get("Platform"), "type": p.get("Type"), "instanceCount": p.get("InstanceCount")})
    else:  # DeviceEvents: keep the antivirus detections (the runtime-protection block), skip the rest
        if p.get("ActionType") != "AntivirusDetection":
            return None
        threat = _json(p.get("AdditionalFields")).get("ThreatName") or "detection"
        c.update(action="detection", operation=p.get("ActionType"), outcome="blocked", resource=threat, actor=p.get("DeviceName"),
                 is_agent=bool(AGENTISH.search(threat)), summary=f"Detection {threat} on {p.get('DeviceName')}",
                 ids={"deviceId": p.get("DeviceId"), "deviceName": p.get("DeviceName"), "reportId": p.get("ReportId")}, correlation_id=None)
    c["latency_ms"] = int((ingest_time - event_time).total_seconds() * 1000) if event_time else None
    return c
