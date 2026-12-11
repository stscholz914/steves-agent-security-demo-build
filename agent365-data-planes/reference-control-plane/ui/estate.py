"""The estate: one row per agent the control plane knows about, built from what the planes hold.

This is the "what exists" side of the reconciliation. It reads the canonical store only (no extra calls to Microsoft), so it
shows exactly what the five planes delivered:
  registry identity  plane 5, source agentIdentity   name, blueprint, enabled, owners, sponsors
  registry package   plane 5, source agentPackage    name, platform, blocked, owners
  Defender inventory plane 3, source AgentsInfo      name, platform, lifecycle
  activity           planes 1, 2 and 4               the last time the agent did anything
  local agents       plane 3, AlertEvidence          agents with no Entra identity (such as a coding assistant on a device)

Limits worth knowing: registry records are snapshots stored only when something changes, so "current state" is the last
recorded change. An agent that was disabled and then enabled again with no other change shows its older state until the next
change. Local agents have no identity, so they are keyed by vendor and name.
"""
import os
import re

GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
IDENTITY_SUFFIX = re.compile(r"\s*(\(Microsoft Copilot Studio\)|Identity|-AgentIdentity)$", re.I)
NIL = "00000000-0000-0000-0000-000000000000"
# Names to leave out of the estate, the way the agents in scope are limited elsewhere (RCP_AGENT_REGEX). A shared test tenant holds
# generated agents that are not part of the evaluation.
EXCLUDE = os.environ.get("RCP_ESTATE_EXCLUDE", "")


def _rows(cur):
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _people(value):
    """Normalize owners or sponsors to [{id, name, upn}]. None means the source could not be read; [] means none are set."""
    if value is None:
        return None
    out = []
    for v in value:
        if isinstance(v, str):
            out.append({"id": v, "name": None, "upn": None})
        elif isinstance(v, dict):
            out.append({"id": v.get("id") or v.get("resourceId"), "name": v.get("name"), "upn": v.get("upn")})
    return out


def _merge_people(a, b):
    if a is None and b is None:
        return None
    seen, out = set(), []
    for p in (a or []) + (b or []):
        if p["id"] not in seen:
            seen.add(p["id"])
            out.append(p)
    return out


def display_name(name):
    """The registry names an agent identity 'Name (Microsoft Copilot Studio)' or 'Name Identity'; the list uses the plain name."""
    return IDENTITY_SUFFIX.sub("", name or "").strip()


def read(conn, activity_days=30):
    with conn.cursor() as cur:
        cur.execute("""SELECT DISTINCT ON (agent_id) agent_id, resource AS name, blueprint_id, outcome, event_time AS created, ids
                       FROM canonical_event WHERE plane = 'inventory' AND source_table = 'agentIdentity' AND agent_id IS NOT NULL
                       ORDER BY agent_id, ingest_time DESC""")
        identities = _rows(cur)
        cur.execute("""SELECT DISTINCT ON (ids->>'packageId') ids->>'packageId' AS package_id, agent_id, resource AS name, outcome,
                              ids->>'platform' AS platform, ids->'owners' AS owners
                       FROM canonical_event WHERE plane = 'inventory' AND source_table = 'agentPackage'
                       ORDER BY ids->>'packageId', ingest_time DESC""")
        packages = _rows(cur)
        cur.execute("""SELECT DISTINCT ON (agent_id) agent_id, actor AS name, resource AS platform, outcome, blueprint_id, event_time
                       FROM canonical_event WHERE plane = 'security' AND source_table IN ('AgentsInfo', 'AIAgentsInfo') AND agent_id IS NOT NULL
                       ORDER BY agent_id, event_time DESC""")
        defender = _rows(cur)
        cur.execute("""SELECT agent_id, plane, max(event_time) AS last_event, count(*) AS records,
                              (array_agg(actor ORDER BY event_time DESC) FILTER (WHERE actor IS NOT NULL))[1] AS actor,
                              (array_agg(agent_type) FILTER (WHERE agent_type IS NOT NULL))[1] AS agent_type FROM canonical_event
                       WHERE agent_id IS NOT NULL AND agent_id ~ '^[0-9a-f-]{36}$' AND is_agent AND event_time > now() - make_interval(days => %s)
                         AND plane IN ('entra', 'execution', 'compliance') AND (plane <> 'entra' OR (action = 'sign-in' AND agent_type ~* '^(agentic|agentid)'))
                       GROUP BY agent_id, plane""", (activity_days,))
        activity = _rows(cur)
        cur.execute("""SELECT t AS agent_id, max(event_time) AS removed_at FROM canonical_event, jsonb_array_elements_text(ids->'targetIds') AS t
                       WHERE plane = 'entra' AND source_table = 'AuditLogs' AND operation ILIKE 'Remove service principal%%' GROUP BY t""")
        removed = {r["agent_id"]: r["removed_at"] for r in _rows(cur)}
        cur.execute("""SELECT ids->'aiAgent'->>'Name' AS name, ids->'aiAgent'->>'Vendor' AS vendor, ids->'aiAgent'->>'AgentType' AS agent_type,
                              ids->'aiAgent'->>'HostingPlatform' AS hosting, max(event_time) AS last_event, count(*) AS records,
                              array_agg(DISTINCT ids->>'deviceName') AS devices
                       FROM canonical_event WHERE plane = 'security' AND ids->'aiAgent' IS NOT NULL AND ids->'aiAgent'->>'Name' IS NOT NULL
                       GROUP BY 1, 2, 3, 4""")
        local = _rows(cur)
    return identities, packages, defender, activity, local, removed


def build(identities, packages, defender, activity, local, removed=None, exclude=None):
    """Merge the plane views into estate rows. Pure function, so it can be tested without a database."""
    est = {}

    def row(key):
        return est.setdefault(key, {"key": key, "agent_id": None, "name": None, "aliases": set(), "blueprint_id": None, "platform": None,
                                    "kind": "inventory-only", "state": None, "owners": None, "sponsors": None, "sources": [],
                                    "activity": {}, "last_activity": None, "devices": None})

    def name_it(r, name, strong=False):
        if not name:
            return
        r["aliases"].add(display_name(name).lower())
        r["aliases"].add(name.lower())
        if strong or not r["name"]:
            r["name"] = display_name(name)

    for i in identities:
        r = row(i["agent_id"])
        r["agent_id"] = i["agent_id"]
        r["kind"] = "agent-identity"
        r["blueprint_id"] = i["blueprint_id"] or r["blueprint_id"]
        r["state"] = i["outcome"]
        ids = i.get("ids") or {}
        r["owners"] = _merge_people(r["owners"], _people(ids.get("owners")))
        r["sponsors"] = _merge_people(r["sponsors"], _people(ids.get("sponsors")))
        r["sources"].append("registry identity")
        name_it(r, i["name"])
    by_alias = {}
    for r in est.values():
        for a in r["aliases"]:
            by_alias.setdefault(a, []).append(r)
    for p in packages:
        aid = p["agent_id"] if p["agent_id"] and GUID.match(p["agent_id"]) else None
        twin = by_alias.get(display_name(p["name"]).lower(), []) if not aid else []
        if len(twin) == 1:
            r, aid = twin[0], twin[0]["agent_id"]      # a package that names no identity but matches one identity by name
        else:
            r = row(aid or "package:" + (p["package_id"] or p["name"] or "?"))
            r["agent_id"] = aid or r["agent_id"]
        if not aid:
            r["kind"] = "package-only"
        r["platform"] = p["platform"] or r["platform"]
        if p["outcome"] == "blocked":
            r["state"] = "blocked"
        elif not r["state"]:
            r["state"] = "enabled"
        r["owners"] = _merge_people(r["owners"], _people(p.get("owners") or []))
        r["sources"].append("registry package")
        name_it(r, p["name"], strong=True)
    for d in defender:
        r = row(d["agent_id"])
        r["agent_id"] = d["agent_id"]
        r["platform"] = r["platform"] or d["platform"]
        r["blueprint_id"] = r["blueprint_id"] or d["blueprint_id"]
        r["sources"].append("Defender inventory")
        name_it(r, d["name"], strong=not r["name"])
    for a in activity:
        if a["agent_id"] == NIL or "blueprint" in (a.get("agent_type") or "").lower():
            continue        # a blueprint signs in to mint agent tokens; it is not an agent instance
        r = row(a["agent_id"])
        r["agent_id"] = a["agent_id"]
        r["activity"][a["plane"]] = {"last": a["last_event"], "records": a["records"]}
        if not r["sources"]:
            r["kind"] = "unregistered"      # signs in or runs as an agent, and no registry or inventory record exists
            r["state"] = "active"
            name_it(r, a.get("actor"))
    for loc in local:
        r = row(f"local:{(loc['vendor'] or '?').lower()}:{loc['name'].lower()}")
        r.update(kind="local", platform=loc["hosting"] or "Local", devices=[d for d in loc["devices"] if d], state="observed")
        r["sources"].append("Defender alert evidence")
        r["activity"]["security"] = {"last": loc["last_event"], "records": loc["records"]}
        name_it(r, loc["name"], strong=True)
    out = []
    skip = re.compile(exclude, re.I) if exclude else None
    for r in est.values():
        if skip and skip.search(r["name"] or ""):
            continue
        r["sources"] = sorted(set(r["sources"]))
        r["aliases"] = sorted(r["aliases"])
        lasts = [v["last"] for v in r["activity"].values() if v.get("last")]
        r["last_activity"] = max(lasts) if lasts else None
        r["state"] = r["state"] or "unknown"
        # An agent identity's ID is never reused, so a removal record for it means it is gone, whatever the last snapshot says.
        r["deletedAt"] = (removed or {}).get(r["agent_id"]) if r["agent_id"] else None
        if r["deletedAt"]:
            r["state"] = "deleted"
        out.append(r)
    return sorted(out, key=lambda r: (r["name"] or "").lower())


def estate(conn, activity_days=30, exclude=None):
    return build(*read(conn, activity_days), exclude=EXCLUDE if exclude is None else exclude)
