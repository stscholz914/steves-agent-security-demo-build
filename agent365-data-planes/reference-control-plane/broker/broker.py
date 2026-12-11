"""Reference Control Plane action broker (the containment loop, README Stage E).

The viewer reads. This broker is the only component that sends commands back to Microsoft products:
Entra Agent ID, Agent 365 (package catalog), Defender (incidents) and Conditional Access.

Design rules:
  - Every command is a proposal first. It shows the target, its current state and the exact request. Nothing runs yet.
  - Tier 0 (annotate) runs at once. Tier 1 (reversible containment) needs an approver. Tier 2 (policy change) needs a
    different approver than the requester, and is off unless tier2Enabled is true.
  - Targets must match allowedTargetRegex, so the broker cannot touch objects outside the evaluation scope.
  - Every step is written to an append-only audit file. After each change the broker reads the object back to verify it.
  - The broker authenticates callers through App Service Authentication and acts through its own managed identity.
  - Set BROKER_READONLY=true to refuse all changes (kill switch).
"""
import datetime as dt
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
MI_ENDPOINT = os.environ.get("IDENTITY_ENDPOINT")
MI_HEADER = os.environ.get("IDENTITY_HEADER")
GRAPH = "https://graph.microsoft.com"

_cfg_env = os.environ.get("BROKER_CONFIG_JSON")
CFG = json.loads(_cfg_env) if _cfg_env else json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
TARGET_RE = re.compile(CFG.get("allowedTargetRegex") or "^$", re.I)
APPROVERS = {a.lower() for a in CFG.get("approvers", [])}
TIER2 = bool(CFG.get("tier2Enabled", False))
TIER2_SEPARATE = bool(CFG.get("tier2SeparateApprover", True))
PROPOSAL_TTL = int(CFG.get("proposalMinutes", 30)) * 60
# On App Service for Linux only /home survives a restart (HOME can point somewhere temporary).
DATA_DIR = "/home/data" if os.path.isdir("/home") and MI_ENDPOINT else os.path.join(os.environ.get("HOME", HERE), "data")
AUDIT_FILE = CFG.get("auditFile") or os.path.join(DATA_DIR, "audit.jsonl")
CA_PREFIX = "RCP-Quarantine-"
PROPOSALS_FILE = os.path.join(os.path.dirname(AUDIT_FILE), "proposals.json")
LOCK = threading.Lock()
PROPOSALS = {}
AUDIT = []
_TOK = {}


def now():
    return dt.datetime.now(dt.timezone.utc)


def pts(s):
    """Parse a Graph timestamp (may carry 7 fractional digits)."""
    return dt.datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", s).replace("Z", "+00:00"))


def iso(t=None):
    return (t or now()).isoformat().replace("+00:00", "Z")


# ---------- audit ----------

def audit(actor, event, **fields):
    rec = {"ts": iso(), "actor": actor, "event": event, **fields}
    with LOCK:
        AUDIT.append(rec)
        try:
            os.makedirs(os.path.dirname(AUDIT_FILE), exist_ok=True)
            with open(AUDIT_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, default=str) + "\n")
        except OSError:
            pass
    return rec


def save_proposals():
    try:
        with LOCK:
            data = json.dumps(list(PROPOSALS.values()), default=str)
        os.makedirs(os.path.dirname(PROPOSALS_FILE), exist_ok=True)
        with open(PROPOSALS_FILE, "w", encoding="utf-8") as f:
            f.write(data)
    except OSError:
        pass


def load_proposals():
    try:
        for p in json.load(open(PROPOSALS_FILE, encoding="utf-8")):
            PROPOSALS[p["id"]] = p
    except (OSError, ValueError):
        pass


def load_audit():
    try:
        with open(AUDIT_FILE, encoding="utf-8") as f:
            AUDIT.extend(json.loads(l) for l in f if l.strip())
    except OSError:
        pass


# ---------- Graph ----------

def token(resource=None):
    """A token for Microsoft Graph, or for another resource (Log Analytics) when `resource` is given. Managed identity only for the latter."""
    key = resource or "graph"
    c = _TOK.get(key)
    if c and c[1] > time.time() + 120:
        return c[0]
    if resource and not MI_ENDPOINT:
        raise RuntimeError("Only the managed identity can read " + resource)
    if MI_ENDPOINT:
        # The platform caches managed identity tokens per resource string for up to a day. After granting a new role,
        # change miResource (for example add or drop a trailing slash) to get a token that carries the new role.
        q = urllib.parse.quote(resource or CFG.get("miResource", GRAPH + "/"), safe="")
        req = urllib.request.Request(f"{MI_ENDPOINT}?resource={q}&api-version=2019-08-01", headers={"X-IDENTITY-HEADER": MI_HEADER})
        j = json.load(urllib.request.urlopen(req, timeout=30))
        tok, exp = j["access_token"], time.time() + 1800
    else:
        creds = json.load(open(CFG["devCredsFile"], encoding="utf-8"))
        data = urllib.parse.urlencode({"client_id": creds["clientId"], "client_secret": creds["secret"],
                                       "scope": GRAPH + "/.default", "grant_type": "client_credentials"}).encode()
        j = json.load(urllib.request.urlopen(urllib.request.Request(
            f"https://login.microsoftonline.com/{creds['tenant']}/oauth2/v2.0/token", data=data), timeout=30))
        tok, exp = j["access_token"], time.time() + int(j.get("expires_in", 3000))
    _TOK[key] = (tok, exp)
    return tok


def graph(method, path, body=None):
    """Returns (status, json-or-text, request-id). Never raises on HTTP errors."""
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"Authorization": "Bearer " + token()}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(GRAPH + path, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(raw) if raw.strip() else {}), r.headers.get("request-id")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw), e.headers.get("request-id")
        except ValueError:
            return e.code, raw[:400], e.headers.get("request-id")


def gerr(code, body):
    if isinstance(body, dict):
        e = body.get("error", {})
        return f"HTTP {code}: {e.get('code', '')} {e.get('message', '')}".strip()
    return f"HTTP {code}: {str(body)[:200]}"


# ---------- actions ----------
# Each action: tier, describe(params) -> (target name, before state, request text), run(params) -> (after state, request id).

class Refused(Exception):
    pass


def _settle(read, ok, tries=8, delay=3):
    """Read-after-write on these services can lag by several seconds, so poll until the change shows (or give up)."""
    val = read()
    for _ in range(tries):
        if ok(val):
            return val, True
        time.sleep(delay)
        val = read()
    return val, ok(val)


def _agent(agent_id):
    code, j, _ = graph("GET", f"/beta/servicePrincipals/{agent_id}/microsoft.graph.agentIdentity?$select=id,displayName,accountEnabled")
    if code != 200:
        raise Refused(f"Agent identity not found or not readable ({gerr(code, j)})")
    return j


def _package(pid):
    code, j, _ = graph("GET", f"/beta/copilot/admin/catalog/packages/{pid}")
    if code != 200:
        raise Refused(f"Package not found or not readable ({gerr(code, j)})")
    return j


def _incident(iid):
    code, j, _ = graph("GET", f"/v1.0/security/incidents/{iid}")
    if code != 200:
        raise Refused(f"Incident not found or not readable ({gerr(code, j)})")
    return j


def _need(p, key):
    v = str(p.get(key) or "").strip()
    if not v or not re.fullmatch(r"[\w\-\.:]{1,128}", v):
        raise Refused(f"Missing or invalid {key}")
    return v


def _in_scope(name):
    if not TARGET_RE.search(name or ""):
        raise Refused(f"'{name}' is outside the allowed target scope (allowedTargetRegex)")


def d_incident_tag(p):
    inc = _incident(_need(p, "incidentId"))
    tag = (p.get("tag") or "").strip()
    if not re.fullmatch(r"[\w\- ]{1,50}", tag):
        raise Refused("Tag must be 1 to 50 letters, digits, spaces or dashes")
    return (f"Incident {inc['id']}: {inc.get('displayName', '')}", {"customTags": inc.get("customTags", [])},
            f"PATCH /v1.0/security/incidents/{inc['id']}  customTags += '{tag}'")


def r_incident_tag(p):
    inc = _incident(p["incidentId"])
    tags = list(dict.fromkeys(inc.get("customTags", []) + [p["tag"].strip()]))
    code, j, rid = graph("PATCH", f"/v1.0/security/incidents/{inc['id']}", {"customTags": tags})
    if code not in (200, 204):
        raise RuntimeError(gerr(code, j))
    want = p["tag"].strip()
    tags, ok = _settle(lambda: _incident(p["incidentId"]).get("customTags") or [], lambda v: want in v)
    return {"customTags": tags, "_verified": ok}, rid


def _d_agent(enable):
    def d(p):
        a = _agent(_need(p, "agentId"))
        _in_scope(a.get("displayName"))
        return (f"Agent identity {a['displayName']}", {"accountEnabled": a.get("accountEnabled")},
                f"PATCH /beta/servicePrincipals/{a['id']}/microsoft.graph.agentIdentity  accountEnabled={str(enable).lower()}")
    return d


def _r_agent(enable):
    def r(p):
        a = _agent(p["agentId"])
        _in_scope(a.get("displayName"))
        code, j, rid = graph("PATCH", f"/beta/servicePrincipals/{a['id']}/microsoft.graph.agentIdentity", {"accountEnabled": enable})
        if code not in (200, 204):
            raise RuntimeError(gerr(code, j))
        val, ok = _settle(lambda: _agent(p["agentId"]).get("accountEnabled"), lambda v: v == enable)
        return {"accountEnabled": val, "_verified": ok}, rid
    return r


def _d_pkg(block):
    def d(p):
        k = _package(_need(p, "packageId"))
        _in_scope(k.get("displayName"))
        return (f"Package {k['displayName']}", {"isBlocked": k.get("isBlocked")},
                f"POST /beta/copilot/admin/catalog/packages/{k['id']}/{'block' if block else 'unblock'}")
    return d


def _r_pkg(block):
    def r(p):
        k = _package(p["packageId"])
        _in_scope(k.get("displayName"))
        code, j, rid = graph("POST", f"/beta/copilot/admin/catalog/packages/{k['id']}/{'block' if block else 'unblock'}")
        if code not in (200, 202, 204):
            raise RuntimeError(gerr(code, j))
        val, ok = _settle(lambda: bool(_package(p["packageId"]).get("isBlocked")), lambda v: v == block)
        return {"isBlocked": val, "_verified": ok}, rid
    return r


def d_ca_quarantine(p):
    a = _agent(_need(p, "agentId"))
    _in_scope(a.get("displayName"))
    mode = p.get("mode", "report-only")
    if mode not in ("report-only", "enforce"):
        raise Refused("mode must be report-only or enforce")
    return (f"Conditional Access policy blocking {a['displayName']}", {"policy": None},
            f"POST /beta/identity/conditionalAccess/policies  block {a['displayName']} ({mode})")


def r_ca_quarantine(p):
    a = _agent(p["agentId"])
    _in_scope(a.get("displayName"))
    state = "enabled" if p.get("mode") == "enforce" else "enabledForReportingButNotEnforced"
    body = {"displayName": f"{CA_PREFIX}{a['displayName']}-{now():%Y%m%d%H%M}", "state": state,
            "conditions": {"clientApplications": {"includeAgentIdServicePrincipals": [a["id"]], "excludeAgentIdServicePrincipals": [],
                                                  "agentIdServicePrincipalFilter": None},
                           "applications": {"includeApplications": ["All"], "excludeApplications": []}},
            "grantControls": {"operator": "AND", "builtInControls": ["block"]}}
    code, j, rid = graph("POST", "/beta/identity/conditionalAccess/policies", body)
    if code not in (200, 201):
        raise RuntimeError(gerr(code, j))
    pid = j["id"]
    val, ok = _settle(lambda: (lambda r: r[1].get("state") if r[0] == 200 else None)(graph("GET", f"/beta/identity/conditionalAccess/policies/{pid}")),
                      lambda v: v == state)
    return {"policyId": pid, "displayName": j["displayName"], "state": val, "_verified": ok}, rid


def _policy(pid):
    code, j, _ = graph("GET", f"/beta/identity/conditionalAccess/policies/{pid}")
    if code != 200:
        raise Refused(f"Policy not found or not readable ({gerr(code, j)})")
    if not j.get("displayName", "").startswith(CA_PREFIX):
        raise Refused(f"Only policies created by this broker (name starts with {CA_PREFIX}) can be released")
    return j


def d_ca_release(p):
    pol = _policy(_need(p, "policyId"))
    return (f"Conditional Access policy {pol['displayName']}", {"state": pol.get("state")},
            f"DELETE /beta/identity/conditionalAccess/policies/{pol['id']}")


def r_ca_release(p):
    pol = _policy(p["policyId"])
    code, j, rid = graph("DELETE", f"/beta/identity/conditionalAccess/policies/{pol['id']}")
    if code not in (200, 204):
        raise RuntimeError(gerr(code, j))
    gone, ok = _settle(lambda: graph("GET", f"/beta/identity/conditionalAccess/policies/{pol['id']}")[0] == 404, lambda v: v)
    return {"deleted": gone, "_verified": ok}, rid


ACTIONS = {
    "incident.tag":        {"tier": 0, "product": "Defender", "describe": d_incident_tag, "run": r_incident_tag, "undo": None},
    "agent.disable":       {"tier": 1, "product": "Entra Agent ID", "describe": _d_agent(False), "run": _r_agent(False), "undo": "agent.enable"},
    "agent.enable":        {"tier": 1, "product": "Entra Agent ID", "describe": _d_agent(True), "run": _r_agent(True), "undo": "agent.disable"},
    "package.block":       {"tier": 1, "product": "Agent 365", "describe": _d_pkg(True), "run": _r_pkg(True), "undo": "package.unblock"},
    "package.unblock":     {"tier": 1, "product": "Agent 365", "describe": _d_pkg(False), "run": _r_pkg(False), "undo": "package.block"},
    "ca.quarantine_agent": {"tier": 2, "product": "Entra Conditional Access", "describe": d_ca_quarantine, "run": r_ca_quarantine, "undo": "ca.release_policy"},
    "ca.release_policy":   {"tier": 2, "product": "Entra Conditional Access", "describe": d_ca_release, "run": r_ca_release, "undo": None},
}


# ---------- workflow ----------

def propose(actor, action, params, reason, meta=None, ttl=None):
    spec = ACTIONS.get(action)
    if not spec:
        raise Refused("Unknown action")
    if spec["tier"] == 2 and not TIER2:
        raise Refused("Tier 2 (policy change) actions are switched off (tier2Enabled is false)")
    if not isinstance(params, dict):
        raise Refused("params must be an object")
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise Refused("A reason of at least 5 characters is required")
    target, before, request = spec["describe"](params)
    pid = uuid.uuid4().hex[:10]
    prop = {"id": pid, "action": action, "tier": spec["tier"], "product": spec["product"], "params": params, "reason": reason[:300],
            "requester": actor, "created": iso(), "expires": iso(now() + dt.timedelta(seconds=ttl or PROPOSAL_TTL)),
            "target": target, "before": before, "request": request, "status": "pending", "undo": spec["undo"],
            "signal": meta, "timeline": {"proposed": iso()}}
    with LOCK:
        PROPOSALS[pid] = prop
    save_proposals()
    audit(actor, "propose", proposalId=pid, action=action, tier=spec["tier"], target=target, before=before, reason=prop["reason"])
    if spec["tier"] == 0 and not meta:
        return execute(pid, actor, auto=True)
    return prop


def _check_approver(prop, actor):
    if actor.lower() not in APPROVERS:
        raise Refused("You are not on the approver list")
    if prop["tier"] == 2 and TIER2_SEPARATE and actor.lower() == prop["requester"].lower():
        raise Refused("Tier 2 needs a different approver than the requester")


def execute(pid, actor, auto=False):
    with LOCK:
        prop = PROPOSALS.get(pid)
    if not prop:
        raise Refused("Unknown proposal")
    if prop["status"] != "pending":
        raise Refused(f"Proposal is already {prop['status']}")
    if time.time() > dt.datetime.fromisoformat(prop["expires"].replace("Z", "+00:00")).timestamp():
        prop["status"] = "expired"
        raise Refused("Proposal expired; propose it again")
    if not auto:
        _check_approver(prop, actor)
    if os.environ.get("BROKER_READONLY", "").lower() == "true":
        raise Refused("Broker is in read-only mode (BROKER_READONLY=true)")
    audit(actor, "approve", proposalId=pid, action=prop["action"], target=prop["target"], auto=auto)
    prop["timeline"]["approved"] = iso()
    try:
        after, rid = ACTIONS[prop["action"]]["run"](prop["params"])
        verified = after.pop("_verified", True)
        status = "done" if verified else "unverified"
        prop.update(status=status, approver=actor, executed=iso(), after=after, graphRequestId=rid)
        prop["timeline"]["verified" if verified else "sentUnverified"] = iso()
        prop["durations"] = durations(prop)
        if prop["action"].startswith(("agent.", "package.")):
            threading.Thread(target=observe_entra, args=(pid,), daemon=True).start()
        audit(actor, "execute", proposalId=pid, action=prop["action"], target=prop["target"], before=prop["before"], after=after,
              graphRequestId=rid, result="ok" if verified else "sent, change not seen on read-back")
    except (Refused, RuntimeError, urllib.error.URLError) as e:
        prop.update(status="failed", approver=actor, executed=iso(), error=str(e)[:300])
        audit(actor, "execute", proposalId=pid, action=prop["action"], target=prop["target"], result="failed", error=str(e)[:300])
    save_proposals()
    return prop


def sweep_expired():
    """A proposal nobody approved ends as expired. Without this a proposal from days ago stayed 'pending' and silenced every new
    signal for the same command through the cooldown check."""
    changed = False
    with LOCK:
        for p in PROPOSALS.values():
            if p["status"] == "pending" and pts(p["expires"]) < now():
                p["status"] = "expired"
                changed = True
    if changed:
        save_proposals()


def reject(pid, actor):
    with LOCK:
        prop = PROPOSALS.get(pid)
    if not prop or prop["status"] != "pending":
        raise Refused("No pending proposal with that id")
    if actor.lower() not in APPROVERS and actor.lower() != prop["requester"].lower():
        raise Refused("Only the requester or an approver can reject")
    prop["status"] = "rejected"
    audit(actor, "reject", proposalId=pid, action=prop["action"], target=prop["target"])
    save_proposals()
    return prop



# ---------- timing ----------

def durations(prop):
    """Seconds between the steps of a proposal. Missing steps are left out."""
    tl = dict(prop.get("timeline") or {})
    sig = prop.get("signal") or {}
    for k in ("firstActivity", "alertCreated"):
        if sig.get(k):
            tl[k] = sig[k]
    chain = [("alertDelay", "firstActivity", "alertCreated"), ("detect", "alertCreated", "detected"),
             ("propose", "detected", "proposed"), ("approval", "proposed", "approved"),
             ("execute", "approved", "verified"), ("toEntraAudit", "approved", "entraAudit"),
             ("activityToBroker", "firstActivity", "detected"), ("endToEnd", "firstActivity", "verified")]
    tl.update({"detected": sig.get("detected")} if sig.get("detected") else {})
    out = {}
    for name, a, b in chain:
        if tl.get(a) and tl.get(b):
            out[name] = round((pts(tl[b]) - pts(tl[a])).total_seconds(), 1)
    return out


def observe_entra(pid):
    """Look for the matching Entra audit record, so the timeline includes the moment Entra itself logged the change."""
    with LOCK:
        prop = PROPOSALS.get(pid)
    if not prop:
        return
    agent_id = prop["params"].get("agentId")
    started = prop["timeline"].get("approved")
    if not agent_id or not started:
        return
    since = urllib.parse.quote(iso(pts(started) - dt.timedelta(seconds=30)), safe="")
    for _ in range(24):
        code, j, _ = graph("GET", f"/v1.0/auditLogs/directoryAudits?$filter=activityDateTime%20ge%20{since}&$top=100")
        if code == 200:
            hits = [a for a in j.get("value", []) if any(r.get("id") == agent_id for r in a.get("targetResources") or [])]
            if hits:
                first = min(hits, key=lambda a: a["activityDateTime"])
                prop["timeline"]["entraAudit"] = first["activityDateTime"]
                prop["entraAudit"] = f"{first.get('activityDisplayName')} by {((first.get('initiatedBy') or {}).get('app') or {}).get('displayName') or 'unknown'}"
                prop["durations"] = durations(prop)
                audit("broker", "observed", proposalId=pid, entraAudit=prop["entraAudit"], at=first["activityDateTime"],
                      durations=prop["durations"])
                save_proposals()
                return
        elif code in (401, 403):
            prop["entraAudit"] = "not checked: " + gerr(code, j)
            save_proposals()
            return
        time.sleep(20)
    prop["entraAudit"] = "not seen within 8 minutes"
    save_proposals()


# ---------- signals: a risk signal proposes a command, a person approves it ----------
# The watcher never approves and never runs anything. It only creates a proposal. Allowed commands are tier 1,
# reversible and aimed at an agent identity or package, never at a device, a user account or a policy.

SIG = CFG.get("signals") or {}
SIGNALS_ON = bool(SIG.get("enabled"))
AUTO_ALLOWED = {"agent.disable", "package.block"}
SIG_TTL = int(SIG.get("proposalMinutes", 240)) * 60
WATCH = {"enabled": SIGNALS_ON, "lastPoll": None, "error": None, "alertsSeen": 0, "matched": 0, "proposed": 0, "rules": []}
SEEN_SIGNALS = set()
RECENT = []


def _agent_for(rule):
    rx = re.compile(rule.get("agentNameRegex") or "^$", re.I)
    c, j, _ = graph("GET", "/beta/servicePrincipals/microsoft.graph.agentIdentity?$select=id,displayName&$top=200")
    if c != 200:
        raise RuntimeError("Could not list agent identities: " + gerr(c, j))
    hits = [a for a in j.get("value", []) if rx.search(a.get("displayName", "")) and TARGET_RE.search(a.get("displayName", ""))]
    if len(hits) != 1:
        raise Refused(f"Rule target must match exactly one agent identity in scope, found {len(hits)}")
    return hits[0]


def handle_alert(alert, replay=False):
    """Match one alert against the rules. Returns a short result string."""
    text = f"{alert.get('title', '')} {alert.get('description', '')} {alert.get('category', '')}"
    results = []
    for rule in SIG.get("rules", []):
        if rule.get("source") in ("toolcalls", "gsa"):
            continue        # handled by poll_toolcalls and poll_gsa
        if rule.get("action") not in AUTO_ALLOWED:
            results.append(f"rule {rule.get('name')} skipped: action not allowed for automatic proposals")
            continue
        if not re.search(rule.get("titleRegex") or "^$", text, re.I):
            continue
        key = f"{alert['id']}:{alert.get('lastActivityDateTime') or alert.get('createdDateTime')}:{rule.get('name')}"
        if key in SEEN_SIGNALS and not replay:
            continue
        detected = iso()
        SEEN_SIGNALS.add(key)
        WATCH["matched"] += 1
        cool = int(rule.get("cooldownMinutes", 60))
        horizon = now() - dt.timedelta(minutes=cool)
        with LOCK:
            busy = [p for p in PROPOSALS.values() if p["action"] == rule["action"] and p.get("signal") and not replay
                    and not p["signal"].get("replay") and (p["status"] == "pending" or pts(p["created"]) > horizon)]
        if busy:
            audit("signal-watcher", "signal", alertId=alert["id"], rule=rule.get("name"), key=key,
                  result=f"skipped: proposal {busy[0]['id']} ({busy[0]['status']}) is within the {cool} minute cooldown")
            results.append("skipped: cooldown or a proposal already pending")
            continue
        try:
            agent = _agent_for(rule)
            # Defender reuses one open alert for repeat detections on the same device, so the alert can be days old while
            # the activity is new. Time the signal from the latest activity and the alert update in that case.
            first, created = alert.get("firstActivityDateTime"), alert.get("createdDateTime")
            last, updated = alert.get("lastActivityDateTime"), alert.get("lastUpdateDateTime")
            reused = bool(last and created and pts(last) > pts(created) + dt.timedelta(minutes=5))
            if reused:
                first, created = last, updated or last
            meta = {"alertId": alert["id"], "alertTitle": alert.get("title"), "severity": alert.get("severity"), "rule": rule.get("name"),
                    "firstActivity": first, "alertCreated": created, "reusedAlert": reused,
                    "detected": detected, "replay": replay, "incidentId": alert.get("incidentId")}
            reason = f"Defender alert: {alert.get('title', '')[:120]} ({alert.get('severity')}), alert {alert['id'][:24]}"
            prop = propose("signal-watcher", rule["action"], {"agentId": agent["id"]}, reason, meta=meta, ttl=SIG_TTL)
            WATCH["proposed"] += 1
            audit("signal-watcher", "signal", alertId=alert["id"], rule=rule.get("name"), key=key, proposalId=prop["id"], replay=replay,
                  result="proposed, waiting for approval")
            results.append(f"proposed {prop['id']}")
        except Refused as e:
            audit("signal-watcher", "signal", alertId=alert["id"], rule=rule.get("name"), key=key, result="not proposed: " + str(e)[:200])
            results.append("not proposed: " + str(e)[:120])
        except RuntimeError as e:
            SEEN_SIGNALS.discard(key)
            results.append("will retry: " + str(e)[:120])
    if results:
        RECENT.insert(0, {"alertId": alert["id"], "title": alert.get("title"), "severity": alert.get("severity"),
                          "created": alert.get("createdDateTime"), "result": "; ".join(results), "replay": replay})
        del RECENT[30:]
    return "; ".join(results) or "no rule matched"


def poll_signals():
    since = urllib.parse.quote(iso(now() - dt.timedelta(minutes=int(SIG.get("lookbackMinutes", 240)))), safe="")
    code, j, _ = graph("GET", f"/v1.0/security/alerts_v2?$filter=lastUpdateDateTime%20ge%20{since}&$top=100")
    if code != 200:
        raise RuntimeError(gerr(code, j))
    alerts = j.get("value", [])
    WATCH["alertsSeen"] = len(alerts)
    WATCH["latest"] = [f"{a.get('lastActivityDateTime', '')[:19]} {a.get('title', '')[:60]}" for a in sorted(alerts, key=lambda x: x.get("lastActivityDateTime", ""))[-5:]]
    horizon = iso(now() - dt.timedelta(minutes=int(SIG.get("lookbackMinutes", 240))))
    for a in sorted(alerts, key=lambda x: x.get("lastActivityDateTime", "")):
        # An alert can be updated (status, owner, comments) long after its activity. Only recent activity is a signal.
        if (a.get("lastActivityDateTime") or a.get("createdDateTime") or "") >= horizon:
            handle_alert(a)
    WATCH["lastPoll"] = iso()
    WATCH["error"] = None


# ---------- tool calls outside an agent's approved list (drill S3) ----------
# The source is the agent's own execution telemetry in Log Analytics (the spans the Agent 365 SDK writes to Application Insights).
# A rule names one agent identity and the tools it is approved to call. A tool-call span for any other tool is a signal. The same
# limits apply as for alerts: the command can only be agent.disable or package.block, the target must be in scope, and a person
# approves. Needs the managed identity to have Log Analytics Reader on the workspace.

LA = CFG.get("logAnalytics") or {}
GUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
TOOL_NAME_RE = re.compile(r"^[\w.\-]{1,80}$")
TOOL_RULES = [r for r in SIG.get("rules", []) if r.get("source") == "toolcalls"]
WATCH["toolcalls"] = {"enabled": bool(TOOL_RULES and LA.get("workspaceId")), "lastPoll": None, "error": None, "callsOutsideList": 0, "proposed": 0}


def la_query(kql, timespan):
    req = urllib.request.Request(f"https://api.loganalytics.io/v1/workspaces/{LA['workspaceId']}/query",
                                 data=json.dumps({"query": kql, "timespan": timespan}).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + token("https://api.loganalytics.io"), "Content-Type": "application/json"})
    try:
        j = json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Log Analytics HTTP {e.code}: {e.read()[:150].decode('utf-8', 'replace')}")
    t = j["tables"][0]
    cols = [c["name"] for c in t["columns"]]
    return [dict(zip(cols, r)) for r in t["rows"]]


def _agent_by_id(agent_id):
    c, j, _ = graph("GET", f"/beta/servicePrincipals/{agent_id}/microsoft.graph.agentIdentity?$select=id,displayName")
    if c != 200:
        raise RuntimeError("Could not read the agent identity: " + gerr(c, j))
    if not TARGET_RE.search(j.get("displayName", "")):
        raise Refused("The agent identity is outside the allowed target scope")
    return j


def handle_toolcall(rule, row, replay=False):
    """One tool-call span outside the approved list becomes at most one proposal."""
    key = f"tool:{row['Id']}:{rule.get('name')}"
    if key in SEEN_SIGNALS and not replay:
        return None
    detected = iso()
    SEEN_SIGNALS.add(key)
    WATCH["toolcalls"]["callsOutsideList"] += 1
    cool = int(rule.get("cooldownMinutes", 60))
    horizon = now() - dt.timedelta(minutes=cool)
    with LOCK:
        busy = [p for p in PROPOSALS.values() if p["action"] == rule["action"] and p.get("signal") and not replay and not p["signal"].get("replay")
                and p["params"].get("agentId") == row["agent"] and (p["status"] == "pending" or pts(p["created"]) > horizon)]
    if busy:
        audit("signal-watcher", "signal", rule=rule.get("name"), key=key, tool=row["tool"], result=f"skipped: proposal {busy[0]['id']} ({busy[0]['status']}) is within the {cool} minute cooldown")
        return "skipped: cooldown or a proposal already pending"
    try:
        agent = _agent_by_id(row["agent"])
        span_time = iso(pts(row["TimeGenerated"]))
        meta = {"source": "toolcalls", "alertId": row["Id"], "alertTitle": f"Tool call outside the approved list: {row['tool']}", "severity": rule.get("severity", "high"),
                "rule": rule.get("name"), "firstActivity": span_time, "alertCreated": iso(pts(row["IngestedAt"])), "detected": detected, "replay": replay,
                "tool": row["tool"], "session": row.get("session"), "trace": row.get("OperationId")}
        reason = f"Tool call outside the approved list: {row['tool']} by {agent['displayName']} (session {row.get('session') or '?'})"
        prop = propose("signal-watcher", rule["action"], {"agentId": agent["id"]}, reason, meta=meta, ttl=SIG_TTL)
        WATCH["toolcalls"]["proposed"] += 1
        audit("signal-watcher", "signal", rule=rule.get("name"), key=key, tool=row["tool"], proposalId=prop["id"], replay=replay, result="proposed, waiting for approval")
        RECENT.insert(0, {"alertId": row["Id"], "title": meta["alertTitle"], "severity": meta["severity"], "created": span_time, "result": f"proposed {prop['id']}", "replay": replay})
        del RECENT[30:]
        return f"proposed {prop['id']}"
    except Refused as e:
        audit("signal-watcher", "signal", rule=rule.get("name"), key=key, tool=row["tool"], result="not proposed: " + str(e)[:200])
        return "not proposed: " + str(e)[:120]
    except RuntimeError as e:
        SEEN_SIGNALS.discard(key)
        return "will retry: " + str(e)[:120]


def poll_toolcalls():
    for rule in TOOL_RULES:
        if rule.get("action") not in AUTO_ALLOWED:
            continue
        agent = rule.get("agentId") or ""
        allowed = rule.get("allowedTools") or []
        if not GUID_RE.match(agent) or not allowed or not all(TOOL_NAME_RE.match(t) for t in allowed):
            raise RuntimeError(f"Rule {rule.get('name')}: agentId must be a GUID and allowedTools a list of plain tool names")
        look = int(rule.get("lookbackMinutes", 30))
        kql = ("AppDependencies | where TimeGenerated > ago(%dm) "
               "| extend op = tostring(Properties['gen_ai.operation.name']), tool = tostring(Properties['gen_ai.tool.name']), agent = tostring(Properties['gen_ai.agent.id']) "
               "| where op == 'execute_tool' and agent == '%s' and tool !in (%s) "
               "| project TimeGenerated, IngestedAt = ingestion_time(), Id, OperationId, tool, agent, session = tostring(Properties['microsoft.session.id']) "
               "| order by TimeGenerated asc" % (look, agent, ", ".join("'%s'" % t for t in allowed)))
        for row in la_query(kql, f"PT{look + 5}M"):
            handle_toolcall(rule, row)
    WATCH["toolcalls"]["lastPoll"] = iso()
    WATCH["toolcalls"]["error"] = None


# ---------- MCP calls blocked by Global Secure Access (drill S4) ----------
# Source: the Global Secure Access traffic log in Microsoft Graph (one record per MCP call, with the tool, the action, the rule and
# the process). A block of a listed tool becomes a proposal to disable the agent identity the rule names. A local agent such as
# Claude Code has no Entra agent identity, so the identity to contain is part of the rule, as it is for Defender alerts.
# Needs the application role NetworkAccess.Read.All.

GSA_RULES = [r for r in SIG.get("rules", []) if r.get("source") == "gsa"]
WATCH["gsa"] = {"enabled": bool(GSA_RULES), "lastPoll": None, "error": None, "records": 0, "blocked": 0, "proposed": 0}
_gsa_since = {"t": None}


def handle_gsa(rule, row, replay=False):
    key = f"gsa:{row.get('id') or row.get('transactionId')}:{rule.get('name')}"
    if key in SEEN_SIGNALS and not replay:
        return None
    detected = iso()
    SEEN_SIGNALS.add(key)
    WATCH["gsa"]["blocked"] += 1
    cool = int(rule.get("cooldownMinutes", 60))
    horizon = now() - dt.timedelta(minutes=cool)
    with LOCK:
        busy = [p for p in PROPOSALS.values() if p["action"] == rule["action"] and p.get("signal") and not replay and not p["signal"].get("replay")
                and p["params"].get("agentId") == rule.get("agentId") and (p["status"] == "pending" or pts(p["created"]) > horizon)]
    if busy:
        audit("signal-watcher", "signal", rule=rule.get("name"), key=key, tool=row.get("mcpPrimitiveName"),
              result=f"skipped: proposal {busy[0]['id']} ({busy[0]['status']}) is within the {cool} minute cooldown")
        return "skipped: cooldown or a proposal already pending"
    try:
        agent = _agent_by_id(rule["agentId"])
        who = row.get("userPrincipalName") or row.get("userId") or "?"
        meta = {"source": "gsa", "alertId": row.get("id") or row.get("transactionId"), "severity": rule.get("severity", "high"), "rule": rule.get("name"),
                "alertTitle": f"MCP call blocked by Global Secure Access: {row.get('mcpPrimitiveName')} ({row.get('policyRuleName') or row.get('policyName') or 'policy'})",
                "firstActivity": row.get("createdDateTime"), "detected": detected, "replay": replay, "tool": row.get("mcpPrimitiveName"),
                "process": row.get("initiatingProcessName"), "agentType": row.get("agentTypeName"), "user": who, "device": row.get("deviceId")}
        reason = f"GSA blocked {row.get('mcpPrimitiveName')} from {row.get('initiatingProcessName') or '?'} ({row.get('agentTypeName') or 'agent'}) for {who}"
        prop = propose("signal-watcher", rule["action"], {"agentId": agent["id"]}, reason, meta=meta, ttl=SIG_TTL)
        WATCH["gsa"]["proposed"] += 1
        audit("signal-watcher", "signal", rule=rule.get("name"), key=key, tool=row.get("mcpPrimitiveName"), proposalId=prop["id"], replay=replay, result="proposed, waiting for approval")
        RECENT.insert(0, {"alertId": meta["alertId"], "title": meta["alertTitle"], "severity": meta["severity"], "created": row.get("createdDateTime"),
                          "result": f"proposed {prop['id']}", "replay": replay})
        del RECENT[30:]
        return f"proposed {prop['id']}"
    except Refused as e:
        audit("signal-watcher", "signal", rule=rule.get("name"), key=key, tool=row.get("mcpPrimitiveName"), result="not proposed: " + str(e)[:200])
        return "not proposed: " + str(e)[:120]
    except RuntimeError as e:
        SEEN_SIGNALS.discard(key)
        return "will retry: " + str(e)[:120]


def poll_gsa():
    look = max(int(r.get("lookbackMinutes", 30)) for r in GSA_RULES)
    since = _gsa_since["t"] or (now() - dt.timedelta(minutes=look))
    flt = urllib.parse.quote(f"createdDateTime ge {iso(since)}", safe="")
    code, j, _ = graph("GET", f"/beta/networkAccess/logs/traffic?$filter={flt}&$top=300")
    if code != 200:
        raise RuntimeError("GSA traffic log: " + gerr(code, j))
    rows = j.get("value", [])
    WATCH["gsa"]["records"] = len(rows)
    newest = since
    for row in sorted(rows, key=lambda r: r.get("createdDateTime") or ""):
        if row.get("createdDateTime") and pts(row["createdDateTime"]) > newest:
            newest = pts(row["createdDateTime"])
        for rule in GSA_RULES:
            if rule.get("action") not in AUTO_ALLOWED:
                continue
            if (row.get("action") or "").lower() != "block" or not row.get("mcpPrimitiveName"):
                continue
            tools = [t.strip() for t in (row.get("mcpPrimitiveName") or "").split(",")]
            if rule.get("tools") and not set(tools) & set(rule["tools"]):
                continue
            if not re.fullmatch(r"[0-9a-f-]{36}", rule.get("agentId", "")):
                raise RuntimeError(f"Rule {rule.get('name')}: agentId must be a GUID")
            handle_gsa(rule, row)
    _gsa_since["t"] = newest - dt.timedelta(minutes=3)      # re-read a short overlap; seen records are skipped by key
    WATCH["gsa"]["lastPoll"] = iso()
    WATCH["gsa"]["error"] = None


def gsawatcher():
    while True:
        try:
            sweep_expired()
            poll_gsa()
        except Exception as e:
            WATCH["gsa"]["error"] = str(e)[:200]
            WATCH["gsa"]["lastPoll"] = iso()
        time.sleep(int(SIG.get("gsaPollSeconds", 15)))


def watcher():
    WATCH["rules"] = [r.get("name") for r in SIG.get("rules", [])]
    while True:
        try:
            sweep_expired()
            poll_signals()
        except Exception as e:
            WATCH["error"] = str(e)[:200]
            WATCH["lastPoll"] = iso()
        time.sleep(int(SIG.get("pollSeconds", 30)))


def toolwatcher():
    """Its own loop and interval: reading the alert list can take a minute, and a tool call should not wait behind it."""
    while True:
        try:
            sweep_expired()
            poll_toolcalls()
        except Exception as e:
            WATCH["toolcalls"]["error"] = str(e)[:200]
            WATCH["toolcalls"]["lastPoll"] = iso()
        time.sleep(int(SIG.get("toolPollSeconds", 10)))


def replay_alert(alert_id):
    if not re.fullmatch(r"[\w\-\.:]{1,160}", alert_id or ""):
        raise Refused("Invalid alert id")
    code, j, _ = graph("GET", f"/v1.0/security/alerts_v2/{alert_id}")
    if code != 200:
        raise Refused("Alert not found or not readable: " + gerr(code, j))
    return handle_alert(j, replay=True)


# ---------- target lists for the page ----------

def _list(out, key, path, build):
    c, j, _ = graph("GET", path)
    if c != 200:
        out["errors"][key] = gerr(c, j)
        return
    for x in (j or {}).get("value", []):
        item = build(x)
        if item:
            out[key].append(item)


def targets():
    out = {"agents": [], "packages": [], "incidents": [], "policies": [], "errors": {}}
    in_scope = lambda x: TARGET_RE.search(x.get("displayName", ""))
    _list(out, "agents", "/beta/servicePrincipals/microsoft.graph.agentIdentity?$select=id,displayName,accountEnabled&$top=200",
          lambda a: {"id": a["id"], "name": a["displayName"], "accountEnabled": a.get("accountEnabled")} if in_scope(a) else None)
    _list(out, "packages", "/beta/copilot/admin/catalog/packages?$top=50",
          lambda k: {"id": k["id"], "name": k["displayName"], "isBlocked": k.get("isBlocked")}
          if (k.get("agentIdentityId") or k.get("type") in ("shared", "lob")) and in_scope(k) else None)
    _list(out, "incidents", "/v1.0/security/incidents?$top=25&$orderby=lastUpdateDateTime%20desc",
          lambda i: {"id": i["id"], "name": i.get("displayName", ""), "status": i.get("status"), "tags": i.get("customTags", [])})
    if TIER2:
        _list(out, "policies", "/beta/identity/conditionalAccess/policies",
              lambda p: {"id": p["id"], "name": p["displayName"], "state": p.get("state")}
              if p.get("displayName", "").startswith(CA_PREFIX) else None)
    out["agents"].sort(key=lambda x: x["name"].lower())
    out["packages"].sort(key=lambda x: x["name"].lower())
    return out

def mask(text):
    for m in CFG.get("mask", []):
        text = re.sub(m["pattern"], m["replacement"], text, flags=re.I)
    return text


# ---------- HTTP ----------

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def actor(self):
        return self.headers.get("X-MS-CLIENT-PRINCIPAL-NAME") or os.environ.get("BROKER_DEV_USER")

    def json_out(self, code, obj):
        self.send(code, mask(json.dumps(obj, default=str)))

    def do_GET(self):
        who = self.actor()
        if not who:
            return self.json_out(401, {"error": "not signed in"})
        u = urllib.parse.urlparse(self.path)
        if u.path in ("/", "/index.html"):
            return self.send(200, open(os.path.join(HERE, "index.html"), "rb").read(), "text/html")
        if u.path == "/api/me":
            return self.json_out(200, {"user": who, "approver": who.lower() in APPROVERS, "tier2Enabled": TIER2, "tier2Separate": TIER2_SEPARATE, "signals": SIGNALS_ON,
                                       "readOnly": os.environ.get("BROKER_READONLY", "").lower() == "true",
                                       "actions": {k: {"tier": v["tier"], "product": v["product"], "undo": v["undo"]} for k, v in ACTIONS.items()}})
        if u.path == "/api/targets":
            try:
                return self.json_out(200, targets())
            except Exception as e:
                return self.json_out(502, {"error": str(e)[:200]})
        if u.path == "/api/proposals":
            sweep_expired()
            with LOCK:
                return self.json_out(200, sorted(PROPOSALS.values(), key=lambda p: p["created"], reverse=True)[:50])
        if u.path == "/api/signals":
            return self.json_out(200, {"watch": WATCH, "recent": RECENT, "allowedActions": sorted(AUTO_ALLOWED)})
        if u.path == "/api/audit":
            with LOCK:
                return self.json_out(200, AUDIT[-200:][::-1])
        self.send(404, "{}")

    def do_POST(self):
        who = self.actor()
        if not who:
            return self.json_out(401, {"error": "not signed in"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20000:
            return self.json_out(413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self.json_out(400, {"error": "bad json"})
        try:
            if self.path == "/api/propose":
                return self.json_out(200, propose(who, body.get("action"), body.get("params") or {}, body.get("reason")))
            if self.path == "/api/approve":
                return self.json_out(200, execute((body.get("id") or ""), who))
            if self.path == "/api/signals/check":
                if who.lower() not in APPROVERS:
                    raise Refused("You are not on the approver list")
                poll_signals()
                return self.json_out(200, {"watch": WATCH, "recent": RECENT})
            if self.path == "/api/signals/replay":
                if who.lower() not in APPROVERS:
                    raise Refused("You are not on the approver list")
                audit(who, "replay", alertId=(body.get("alertId") or "")[:160])
                return self.json_out(200, {"result": replay_alert(body.get("alertId")), "watch": WATCH, "recent": RECENT})
            if self.path == "/api/reject":
                return self.json_out(200, reject((body.get("id") or ""), who))
        except Refused as e:
            audit(who, "refused", path=self.path, error=str(e)[:300])
            return self.json_out(409, {"error": str(e)})
        except Exception as e:
            return self.json_out(500, {"error": str(e)[:300]})
        self.send(404, "{}")


def main():
    load_audit()
    load_proposals()
    for r in AUDIT:
        if r.get("event") == "signal" and r.get("key") and not r.get("replay"):
            SEEN_SIGNALS.add(r["key"])
    if SIGNALS_ON:
        threading.Thread(target=watcher, daemon=True).start()
        if WATCH["toolcalls"]["enabled"]:
            threading.Thread(target=toolwatcher, daemon=True).start()
        if WATCH["gsa"]["enabled"]:
            threading.Thread(target=gsawatcher, daemon=True).start()
    port = int(os.environ.get("PORT") or os.environ.get("WEBSITES_PORT") or CFG.get("port", 8760))
    host = "0.0.0.0" if MI_ENDPOINT else "127.0.0.1"
    print(f"Reference Control Plane broker on http://{host}:{port}  tier2={TIER2}  scope={TARGET_RE.pattern}")
    ThreadingHTTPServer((host, port), H).serve_forever()


if __name__ == "__main__":
    main()
