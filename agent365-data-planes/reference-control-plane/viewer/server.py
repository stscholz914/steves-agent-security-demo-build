"""Reference Control Plane viewer: read-only local page that shows the five Agent 365 data planes arriving.

Reads three Event Hubs (Entra, Agent 365 observability, Defender XDR), polls the Purview Management
Activity API and Microsoft Graph, normalizes everything into one envelope and serves a small web page.
Shows live data from the evaluation tenant (test agents only, no customer data). No secrets are stored in this file; credentials come from the Azure CLI sign-in
and an optional probe app file referenced in the config.
"""
import collections
import datetime as dt
import hashlib
import json
import os
import re
import statistics
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.loads(os.environ["RCP_CONFIG_JSON"]) if os.environ.get("RCP_CONFIG_JSON") else json.load(
    open(os.environ.get("RCP_CONFIG", os.path.join(HERE, "config.local.json")), encoding="utf-8"))
# Hosted mode: App Service injects a managed identity endpoint, so no secret or CLI sign-in is needed.
MI_ENDPOINT = os.environ.get("IDENTITY_ENDPOINT")
MI_HEADER = os.environ.get("IDENTITY_HEADER")

PLANES = {
    "entra": {"n": 1, "name": "Entra Agent ID", "q": "Which agent identity acted, and was it allowed?"},
    "execution": {"n": 2, "name": "Agent 365 observability", "q": "What did the agent do while running?"},
    "security": {"n": 3, "name": "Defender XDR", "q": "Was it suspicious, and did protection act?"},
    "compliance": {"n": 4, "name": "Purview", "q": "What data, which policy, what audit record?"},
    "inventory": {"n": 5, "name": "Agent 365 registry", "q": "What agents exist and who owns them?"},
}
NOISY_TABLES = set(CFG.get("noisyTables", [
    "DeviceRegistryEvents", "DeviceFileEvents", "DeviceImageLoadEvents", "DeviceNetworkEvents",
    "DeviceProcessEvents", "DeviceLogonEvents", "DeviceFileCertificateInfo", "DeviceNetworkInfo",
    "CloudStorageAggregatedEvents", "CloudAuditEvents",
]))

# Defender tables where the name pattern may mark a record as agent activity. Inventory tables (DeviceInfo,
# DeviceNetworkInfo and so on) mention many names by chance, so they are left out.
# DeviceEvents is left out: its records describe processes on devices, and a name pattern such as a demo company name matches
# ordinary domain controller events. Only antivirus detections named AIMCP are marked as agent activity there.
REGEX_TABLES = {"AlertInfo", "AlertEvidence", "BehaviorInfo", "BehaviorEntities", "CloudAppEvents"}
AGENT_RE = re.compile(CFG["agentRegex"], re.I) if CFG.get("agentRegex") else None
EVENTS = collections.deque(maxlen=30000)
SEEN = set()
LOCK = threading.Lock()
STATUS = {p: {"error": None, "detail": {}, "lastPoll": None} for p in PLANES}


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def parse_ts(s):
    if not s:
        return None
    s = re.sub(r"(\.\d{6})\d+", r"\1", str(s)).replace("Z", "+00:00")
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def iso(t):
    return t.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z") if t else None


def add(plane, source, event_time, arrival, action, agent, user, outcome, summary, keys, raw, agentic=False, noise=False, trust_source=False):
    # agentic comes from the source when it says so. The name pattern (agentRegex) is only a fallback: it is skipped
    # for noisy tables and when trust_source is set (the source answered explicitly, for example agentType notAgentic).
    eid = hashlib.sha1((plane + json.dumps(raw, sort_keys=True, default=str)).encode()).hexdigest()[:16]
    with LOCK:
        if eid in SEEN:
            return
        SEEN.add(eid)
        if AGENT_RE and not agentic and not noise and not trust_source and AGENT_RE.search(json.dumps(raw, default=str)):
            agentic = True
        et = parse_ts(event_time) if isinstance(event_time, str) else event_time
        latency = None
        if et and arrival:
            latency = max(0.0, (arrival - et).total_seconds())
        EVENTS.append({
            "id": eid, "plane": plane, "source": source, "eventTime": iso(et), "arrival": iso(arrival or utcnow()),
            "latencySec": latency, "action": action, "agent": agent, "user": user, "outcome": outcome,
            "summary": summary, "keys": {k: v for k, v in keys.items() if v}, "agentic": agentic, "noise": noise, "raw": raw,
        })


def mask(text):
    for m in CFG.get("mask", []):
        text = re.sub(m["pattern"], m["replacement"], text, flags=re.I)
    return text


# ---------- normalizers (Event Hub records) ----------

def norm_entra(r, arrival):
    p = r.get("properties", {}) or {}
    cat = r.get("category", "")
    t = r.get("time")
    keys = {"correlationId": r.get("correlationId") or p.get("correlationId")}
    if cat == "AuditLogs":
        tr = (p.get("targetResources") or [{}])[0]
        target = tr.get("displayName") or ""
        actor = r.get("identity") or ""
        at = p.get("agentType")
        agentic = bool(at) and at != "notAgentic"
        keys["agentType"] = at
        add("entra", "AuditLogs", t, arrival, r.get("operationName"), actor, None, p.get("result"),
            f"{r.get('operationName')}: {target}".strip(": "), keys, r, agentic=agentic, trust_source=(at == "notAgentic"))
    elif "SignIn" in cat:
        ag = p.get("agent") or {}
        agentic = ag.get("agentType") not in (None, "notAgentic")
        keys.update({"agentType": ag.get("agentType"), "appId": p.get("appId"), "userId": p.get("userId")})
        ok = str(r.get("resultType", p.get("status", {}).get("errorCode", ""))) in ("0", "")
        add("entra", cat, t, arrival, "Sign-in", p.get("appDisplayName"), p.get("userPrincipalName"),
            "success" if ok else "failure", f"{p.get('appDisplayName')} to {p.get('resourceDisplayName')}", keys, r, agentic=agentic,
            trust_source=(ag.get("agentType") == "notAgentic"))
    else:
        add("entra", cat, t, arrival, r.get("operationName") or cat, r.get("identity"), None, p.get("riskLevel") or p.get("result"),
            f"{cat}: {p.get('riskEventType') or p.get('riskDetail') or ''}", keys, r, agentic=True)


def norm_defender(r, arrival):
    table = (r.get("category") or "").replace("AdvancedHunting-", "")
    p = r.get("properties", {}) or {}
    t = p.get("Timestamp") or r.get("time")
    action = p.get("ActionType") or p.get("Title") or table
    summary = f"{table}: {action}"
    outcome = None
    agentic = False
    if action == "AntivirusDetection":
        try:
            af = json.loads(p.get("AdditionalFields") or "{}")
        except ValueError:
            af = {}
        summary = f"Detection {af.get('ThreatName', '')} on {p.get('DeviceName', '')}"
        outcome = "blocked"
        agentic = "AIMCP" in (af.get("ThreatName") or "")
    elif table in ("AlertInfo", "BehaviorInfo", "AlertEvidence"):
        entity = f" ({p.get('EntityType')})" if table == "AlertEvidence" and p.get("EntityType") else ""
        summary = f"{table}{entity}: {p.get('Title') or p.get('Description') or action}"
        outcome = p.get("Severity")
        blob = json.dumps(p).lower()
        agentic = "agent" in blob or "prompt injection" in blob or "promptinjection" in blob
    keys = {"deviceName": p.get("DeviceName"), "alertId": p.get("AlertId"), "reportId": p.get("ReportId")}
    add("security", table, t, arrival, action, p.get("DeviceName") or p.get("AccountUpn"), p.get("AccountUpn"), outcome,
        summary, keys, r, agentic=agentic, noise=table in NOISY_TABLES and action != "AntivirusDetection",
        trust_source=table not in REGEX_TABLES)


def norm_otel(r, arrival):
    p = r.get("properties", r) or {}
    add("execution", r.get("category") or "otel", r.get("time") or p.get("timestamp"), arrival, r.get("operationName") or r.get("name"),
        p.get("agent.name") or p.get("agentId"), None, None, json.dumps(p)[:140], {"traceId": r.get("traceId") or p.get("traceId")}, r, agentic=True)


NORMALIZERS = {"entra": norm_entra, "security": norm_defender, "execution": norm_otel}


def eh_consumer(plane, hub):
    from azure.eventhub import EventHubConsumerClient
    from azure.identity import AzureCliCredential, ManagedIdentityCredential
    start = utcnow() - dt.timedelta(minutes=CFG.get("lookbackMinutes", 120))
    while True:
        try:
            cred = ManagedIdentityCredential() if MI_ENDPOINT else AzureCliCredential(tenant_id=CFG["tenantId"])
            client = EventHubConsumerClient(CFG["namespace"], hub, "$Default", credential=cred)

            def on_event(ctx, ev):
                if ev is None:
                    return
                STATUS[plane]["lastPoll"] = iso(utcnow())
                try:
                    body = json.loads(ev.body_as_str())
                except ValueError:
                    return
                for r in body.get("records", []):
                    try:
                        NORMALIZERS[plane](r, ev.enqueued_time)
                    except Exception as e:  # keep the stream alive on odd records
                        STATUS[plane]["error"] = f"normalize: {e}"

            STATUS[plane]["error"] = None
            with client:
                client.receive(on_event=on_event, starting_position=start)
        except Exception as e:
            STATUS[plane]["error"] = str(e)[:200]
            start = utcnow() - dt.timedelta(minutes=2)
            time.sleep(10)


# ---------- pollers (Purview, registry) ----------

def probe_creds():
    if MI_ENDPOINT:
        return {"tenant": CFG["tenantId"], "mi": True}
    path = CFG.get("probeCredsFile")
    if path and os.path.exists(path):
        return json.load(open(path, encoding="utf-8"))
    return None


def token(creds, scope, mi_resource=None):
    if creds.get("mi"):
        res = mi_resource or scope.replace("/.default", "")
        quoted = urllib.parse.quote(res, safe="")
        url = f"{MI_ENDPOINT}?resource={quoted}&api-version=2019-08-01"
        req = urllib.request.Request(url, headers={"X-IDENTITY-HEADER": MI_HEADER})
        return json.load(urllib.request.urlopen(req, timeout=30))["access_token"]
    data = urllib.parse.urlencode({"client_id": creds["clientId"], "client_secret": creds["secret"], "scope": scope,
                                   "grant_type": "client_credentials"}).encode()
    url = f"https://login.microsoftonline.com/{creds['tenant']}/oauth2/v2.0/token"
    return json.load(urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30))["access_token"]


def http_json(url, tok):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, None


def purview_poller():
    creds = probe_creds()
    if not creds:
        STATUS["compliance"]["detail"] = {"state": "not configured"}
        return
    scope = [re.compile(p, re.I) for p in CFG.get("purviewScope", [])]
    seen_blobs = set()
    dropped = 0
    started = False
    while True:
        try:
            tok = token(creds, "https://manage.office.com/.default")
            base = f"https://manage.office.com/api/v1.0/{creds['tenant']}/activity/feed"
            if creds.get("mi") and not started:
                # Subscriptions belong to the calling app, so the hosted identity starts its own (a repeat start is harmless).
                for ct in CFG.get("purviewContentTypes", ["Audit.General", "DLP.All"]):
                    try:
                        urllib.request.urlopen(urllib.request.Request(
                            f"{base}/subscriptions/start?contentType={ct}", data=b"", method="POST",
                            headers={"Authorization": f"Bearer {tok}", "Content-Length": "0"}), timeout=60)
                    except urllib.error.HTTPError:
                        pass
                started = True
            end = utcnow()
            start = end - dt.timedelta(hours=23)
            blobs = 0
            for ct in CFG.get("purviewContentTypes", ["Audit.General", "DLP.All"]):
                url = f"{base}/subscriptions/content?contentType={ct}&startTime={start:%Y-%m-%dT%H:%M:%S}&endTime={end:%Y-%m-%dT%H:%M:%S}"
                code, items = http_json(url, tok)
                for it in items or []:
                    blobs += 1
                    if it["contentId"] in seen_blobs:
                        continue
                    seen_blobs.add(it["contentId"])
                    arrival = parse_ts(it.get("contentCreated")) or utcnow()
                    c2, recs = http_json(it["contentUri"], tok)
                    for r in recs or []:
                        # The audit feed is tenant-wide, so only records for the agents and devices in scope are kept.
                        if scope and not any(s.search(json.dumps(r)) for s in scope):
                            dropped += 1
                            continue
                        a365 = r.get("Workload") == "Agent365"
                        keys = {"correlationId": r.get("CorrelationId"), "recordId": r.get("Id")}
                        if a365:
                            keys.update({"agentId": r.get("AgentId"), "blueprintId": r.get("AgentBlueprintId"), "traceId": r.get("TraceId"),
                                         "sessionIdentity": r.get("SessionIdentity"), "opId": r.get("OpId"), "parentId": r.get("ParentId")})
                        add("execution" if a365 else "compliance",
                            f"Purview audit / {r.get('Workload', '')}", r.get("CreationTime"), arrival, r.get("Operation"),
                            r.get("AgentId") or r.get("UserId"), r.get("UserId"), r.get("ResultStatus") or r.get("ErrorCode") or None,
                            f"{r.get('Operation')} {r.get('ToolName') or r.get('ObjectId') or ''}"[:160], keys, r,
                            agentic=a365 or "agent" in str(r.get("Operation", "")).lower())
            STATUS["compliance"]["detail"] = {"subscriptions": "enabled", "content blobs seen": blobs, "records outside scope": dropped}
            STATUS["compliance"]["error"] = None
        except Exception as e:
            STATUS["compliance"]["error"] = str(e)[:200]
        STATUS["compliance"]["lastPoll"] = iso(utcnow())
        time.sleep(CFG.get("pollSeconds", 120))

def registry_poller():
    creds = probe_creds()
    if not creds:
        STATUS["inventory"]["detail"] = {"state": "not configured"}
        return
    name_re = re.compile(CFG.get("inventoryNameFilter", "."))
    while True:
        try:
            tok = token(creds, "https://graph.microsoft.com/.default")
            g = "https://graph.microsoft.com"
            code, ai = http_json(f"{g}/beta/servicePrincipals/microsoft.graph.agentIdentity?$top=200", tok)
            shown = 0
            for a in (ai or {}).get("value", []):
                if not name_re.search(a.get("displayName", "")):
                    continue
                shown += 1
                add("inventory", "agentIdentity", a.get("createdDateTime"), None, "Agent identity present", a.get("displayName"),
                    None, "enabled" if a.get("accountEnabled") else "disabled",
                    f"{a.get('displayName')} (blueprint {a.get('agentIdentityBlueprintId', '')[:8]})",
                    {"agentId": a.get("id"), "blueprintId": a.get("agentIdentityBlueprintId")}, a, agentic=True)
            rc, _ = http_json(f"{g}/beta/agentRegistry/agentInstances?$top=1", tok)
            # The Graph agentRegistry API is being replaced by the Agent 365 registry, which is read through the
            # Copilot package catalog. Agent packages (type shared or lob, or carrying an agent identity) are the
            # registry entries: platform, owner and the linked agent identity come back with each one.
            pc, pk = http_json(f"{g}/beta/copilot/admin/catalog/packages?$top=50", tok)
            pkgs = 0
            for p in (pk or {}).get("value", []):
                if not (p.get("agentIdentityId") or p.get("type") in ("shared", "lob")):
                    continue
                if not name_re.search(p.get("displayName", "")):
                    continue
                pkgs += 1
                owners = ", ".join(o.get("resourceId", "")[:8] for o in (p.get("owners") or []))
                add("inventory", "agentPackage", p.get("createdDateTime"), None, "Agent in registry (package catalog)",
                    p.get("displayName"), None, "blocked" if p.get("isBlocked") else (p.get("requestStatus") or "available"),
                    f"{p.get('displayName')} ({p.get('platform') or p.get('type')}, owner {owners or 'none'})",
                    {"agentId": p.get("agentIdentityId"), "packageId": p.get("id"), "appId": p.get("appId")}, p, agentic=True)
            STATUS["inventory"]["detail"] = {
                "agent identities shown": shown,
                "agent packages shown": pkgs,
                "agent identity API": f"HTTP {code}",
                "agentRegistry API (being retired)": f"HTTP {rc}",
                "package catalog API": f"HTTP {pc}",
            }
            STATUS["inventory"]["error"] = None
        except Exception as e:
            STATUS["inventory"]["error"] = str(e)[:200]
        STATUS["inventory"]["lastPoll"] = iso(utcnow())
        time.sleep(CFG.get("pollSeconds", 120))


def http_text(url, tok):
    # Like http_json but keeps the status and error text, so an API failure can be shown instead of hidden.
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:600]


def alert_payload(alert_id):
    """Fetch one Defender alert (with its evidence) from the Microsoft Graph security API."""
    creds = probe_creds()
    if not creds:
        return 503, {"error": "not configured"}
    # The platform caches managed identity tokens for up to a day. A trailing slash on the resource gets a fresh
    # token, so a role granted a moment ago works straight away.
    tok = token(creds, "https://graph.microsoft.com/.default", mi_resource="https://graph.microsoft.com/")
    base = "https://graph.microsoft.com/v1.0/security/alerts_v2"
    code, text = http_text(f"{base}/{urllib.parse.quote(alert_id, safe='')}", tok)
    if code == 404:
        flt = urllib.parse.quote(f"providerAlertId eq '{alert_id}'", safe="")
        code, text = http_text(f"{base}?$filter={flt}&$top=1", tok)
        if code == 200:
            vals = json.loads(text).get("value") or []
            if not vals:
                return 404, {"error": "alert not found"}
            return 200, vals[0]
    try:
        return code, json.loads(text)
    except ValueError:
        return code, {"error": text}


def gsa_poller():
    """Reads Global Secure Access traffic (one record per MCP call) from Graph and keeps the agentic ones.

    The same logs did not reach Event Hubs through the Entra diagnostic category, so Graph is the working path.
    Needs the application role NetworkAccess.Read.All.
    """
    creds = probe_creds()
    if not creds:
        return
    since = utcnow() - dt.timedelta(minutes=CFG.get("lookbackMinutes", 120))
    detail = STATUS["entra"]["detail"]
    while True:
        try:
            # The platform caches managed identity tokens per resource name for up to a day, so a token cached before a
            # role was granted lacks that role. Asking for Graph by its application ID gives this poller its own cache entry.
            tok = token(creds, "https://graph.microsoft.com/.default", mi_resource="00000003-0000-0000-c000-000000000000")
            flt = urllib.parse.quote(f"createdDateTime ge {since:%Y-%m-%dT%H:%M:%SZ}", safe="")
            url = f"https://graph.microsoft.com/beta/networkAccess/logs/traffic?$filter={flt}&$top=300"
            rows, pages, code = [], 0, 200
            while url and pages < 10:
                code, text = http_text(url, tok)
                if code != 200:
                    detail["GSA traffic API"] = f"HTTP {code}"
                    break
                body = json.loads(text)
                rows += body.get("value", [])
                url = body.get("@odata.nextLink")
                pages += 1
            kept = 0
            newest = since
            for r in rows:
                t = parse_ts(r.get("createdDateTime"))
                if t and t > newest:
                    newest = t
                if not (r.get("isAgentic") or r.get("mcpPrimitiveName")):
                    continue
                kept += 1
                tool = r.get("mcpPrimitiveName") or ""
                rule = " / ".join(x for x in (r.get("policyName"), r.get("policyRuleName")) if x)
                act = (r.get("action") or "").upper()
                summary = f"MCP {act}: {tool}" if tool else f"MCP traffic {r.get('httpMethod', '')} {r.get('responseCode', '')}".strip()
                if rule:
                    summary += f" ({rule})"
                keys = {"connectionId": r.get("connectionId"), "transactionId": r.get("transactionId"),
                        "userId": r.get("userId"), "deviceId": r.get("deviceId"), "agenticSessionId": r.get("agenticSessionId")}
                add("entra", "GSA traffic (Graph)", r.get("createdDateTime"), None, "MCP call", r.get("agentTypeName") or r.get("initiatingProcessName"),
                    r.get("userPrincipalName"), (r.get("action") or None), summary, keys, r, agentic=bool(r.get("isAgentic")))
            if code == 200:
                detail["GSA traffic API"] = "HTTP 200"
                detail["GSA agentic transactions seen"] = kept
            # Re-read a short overlap each time. Records already seen are ignored by the de-duplication in add().
            since = max(since, newest - dt.timedelta(minutes=10))
        except Exception as e:
            detail["GSA traffic API"] = f"error: {str(e)[:100]}"
        time.sleep(CFG.get("pollSeconds", 120))


# ---------- API ----------

NOTES = {
    "execution": "Direct export to a customer Application Insights is still being confirmed with the product group. Execution spans (workload Agent365) are visible through the Purview audit feed.",
}


def status_payload():
    out = []
    with LOCK:
        evs = list(EVENTS)
    for pid, meta in PLANES.items():
        mine = [e for e in evs if e["plane"] == pid]
        shown = [e for e in mine if not e["noise"]]
        lat = [e["latencySec"] for e in mine if e["latencySec"] is not None]
        last = max((e["arrival"] for e in mine), default=None)
        st = STATUS[pid]
        if mine:
            state = "delivering"
        elif pid in ("compliance", "execution") and STATUS["compliance"]["detail"].get("subscriptions") == "enabled":
            state = "waiting for data"
        else:
            state = "waiting"
        stage = (CFG.get("stageNotes") or {}).get(pid) if not mine else None
        out.append({"plane": pid, "number": meta["n"], "name": meta["name"], "question": meta["q"], "state": state, "stage": stage,
                    "total": len(mine), "shown": len(shown), "agentic": sum(1 for e in mine if e["agentic"]),
                    "medianLatencySec": round(statistics.median(lat), 1) if lat else None, "lastArrival": last,
                    "detail": st["detail"], "error": st["error"], "note": NOTES.get(pid)})
    return out


def events_payload(qs):
    plane = (qs.get("plane") or [""])[0]
    q = (qs.get("q") or [""])[0].lower()
    noisy = (qs.get("noisy") or ["0"])[0] == "1"
    agentic = (qs.get("agentic") or ["0"])[0] == "1"
    limit = int((qs.get("limit") or ["200"])[0])
    with LOCK:
        evs = list(EVENTS)
    res = []
    for e in sorted(evs, key=lambda x: x["eventTime"] or "", reverse=True):
        if plane and e["plane"] != plane:
            continue
        if e["noise"] and not noisy:
            continue
        if agentic and not e["agentic"]:
            continue
        hay = (e["summary"] + " " + (e["action"] or "") + " " + (e["agent"] or "") + " " + " ".join(map(str, e["keys"].values()))).lower()
        if q and q not in hay:
            continue
        res.append({k: v for k, v in e.items() if k != "raw"})
        if len(res) >= limit:
            break
    return res


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            return self.send(200, open(os.path.join(HERE, "index.html"), "rb").read(), "text/html")
        if u.path == "/api/status":
            return self.send(200, mask(json.dumps({"planes": status_payload(), "now": iso(utcnow())})))
        if u.path == "/api/events":
            return self.send(200, mask(json.dumps(events_payload(qs))))
        if u.path == "/api/event":
            eid = (qs.get("id") or [""])[0]
            with LOCK:
                found = next((e for e in EVENTS if e["id"] == eid), None)
            return self.send(200 if found else 404, mask(json.dumps(found or {}, default=str, indent=2)))
        if u.path == "/api/alert":
            code, body = alert_payload((qs.get("id") or [""])[0])
            return self.send(code, mask(json.dumps(body, default=str, indent=2)))
        if u.path == "/api/portal":
            # Used only to build the "Open in Defender" link target. It is not displayed on the page.
            return self.send(200, json.dumps({"tenantId": CFG["tenantId"]}))
        self.send(404, "{}")


def main():
    for plane, key in (("entra", "entra"), ("security", "defender"), ("execution", "otel")):
        hub = CFG["hubs"].get(key)
        if hub:
            threading.Thread(target=eh_consumer, args=(plane, hub), daemon=True).start()
    threading.Thread(target=purview_poller, daemon=True).start()
    threading.Thread(target=registry_poller, daemon=True).start()
    threading.Thread(target=gsa_poller, daemon=True).start()
    hosted = bool(MI_ENDPOINT)
    port = int(os.environ.get("PORT") or os.environ.get("WEBSITES_PORT") or CFG.get("port", 8750))
    host = "0.0.0.0" if hosted else "127.0.0.1"
    print(f"Reference Control Plane viewer on http://{host}:{port}  (Ctrl+C to stop)")
    ThreadingHTTPServer((host, port), H).serve_forever()


if __name__ == "__main__":
    main()


