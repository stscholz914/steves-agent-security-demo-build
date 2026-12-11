"""Reference Control Plane: API and UI. Reads the canonical and raw stores; starts the plane adapters named in RCP_PLANES."""
import datetime
import json
import os
import re
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles

from adapters import common, db
from ui import copilot as copilot_mod, correlate, estate as estate_mod, reconcile as reconcile_mod

HERE = os.path.dirname(os.path.abspath(__file__))
MASKS = json.loads(os.environ.get("RCP_MASKS", "[]"))
PLANES = ["entra", "execution", "security", "compliance", "inventory"]
# How often each poller touches its state, so a slow poller is not shown as stalled.
POLL_SECONDS = {"compliance": int(os.environ.get("RCP_PURVIEW_POLL_SECONDS", "300")), "inventory": int(os.environ.get("RCP_REGISTRY_POLL_SECONDS", "600"))}
PLANE_NAMES = {"entra": "1 Entra Agent ID", "execution": "2 Execution telemetry", "security": "3 Defender XDR",
               "compliance": "4 Purview", "inventory": "5 Registry"}
COLUMNS = ("event_id, plane, source_table, event_time, source_time, enqueued_time, ingest_time, latency_ms, tenant_id, agent_id, "
           "blueprint_id, agent_type, user_id, conversation_id, invocation_id, correlation_id, resource, action, operation, "
           "outcome, severity, label, actor, summary, is_agent, raw_ref, ids")


# Who may open the access log: a comma-separated list of user names or object ids. Empty means any signed-in user.
AUDITORS = {a.strip().lower() for a in os.environ.get("RCP_AUDITORS", "").split(",") if a.strip()}
# Polling endpoints are logged at most once per user per interval, so the log shows people and not the page refreshing.
SAMPLE_SECONDS = int(os.environ.get("RCP_ACCESS_SAMPLE_SECONDS", "300"))
# Endpoints where the log row is written first, and a failure to write it means the request is refused.
STRICT = ("/api/event/", "/api/remap", "/api/access-log", "/api/copilot/")
CATEGORY = {"/api/events": "list", "/api/agents": "list", "/api/coverage": "list", "/api/status": "summary", "/api/volumes": "summary",
            "/api/remap": "remap", "/api/access-log": "view-access-log", "/": "open-ui", "/api/estate": "list", "/api/reconcile": "list",
            "/api/transactions": "list", "/api/transaction": "list", "/api/runs": "list"}
_last_sample = {}
_log_failures = 0


def mask(text):
    for m in MASKS:
        text = re.sub(m["pattern"], m["replacement"], text, flags=re.I)
    return text


def out(obj, status=200):
    return JSONResponse(content=json.loads(mask(json.dumps(obj, default=str))), status_code=status)


def rows(cur):
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def adapter_config():
    return {"namespace": os.environ.get("EH_NAMESPACE", ""), "group": os.environ.get("EH_CONSUMER_GROUP", "rcp-adapter"),
            "hubs": {"entra": os.environ.get("EH_ENTRA_HUB", "entra-agent-identity"),
                     "security": os.environ.get("EH_SECURITY_HUB", ""), "execution": os.environ.get("EH_EXECUTION_HUB", "")}}


@asynccontextmanager
async def lifespan(app):
    planes = [p.strip() for p in os.environ.get("RCP_PLANES", "entra").split(",") if p.strip() in PLANES]
    stop = common.start_planes(planes, adapter_config()) if os.environ.get("RCP_RUN_ADAPTER", "1") == "1" else None
    yield
    if stop:
        stop.set()


app = FastAPI(title="Reference Control Plane", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def plane_state(p, now):
    poll, last = p.get("last_poll"), p.get("last_ingest")
    if p.get("status") == "error":
        return "error"
    if not poll or (now - poll).total_seconds() > max(120, POLL_SECONDS.get(p["plane"], 0) * 2 + 60):
        return "stalled"        # the adapter has not polled recently
    if last and (now - last).total_seconds() < 1800:
        return "delivering"
    return "idle"               # alive and up to date, nothing new lately


@app.get("/api/status")
def status():
    now = datetime.datetime.now(datetime.timezone.utc)
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT plane, last_enqueued_time, last_poll, status, error, records_seen FROM adapter_state")
        states = {r["plane"]: r for r in rows(cur)}
        cur.execute("""SELECT plane, count(*) AS total, count(*) FILTER (WHERE is_agent) AS agent_records, max(ingest_time) AS last_ingest,
                              count(*) FILTER (WHERE is_agent AND action = 'sign-in') AS agent_signins,
                              -- the source's own delay: activity time to the moment it reached the hub or feed
                              percentile_cont(0.5)  WITHIN GROUP (ORDER BY extract(epoch FROM enqueued_time - event_time) * 1000)
                                FILTER (WHERE event_time > now() - interval '24 hours' AND enqueued_time IS NOT NULL) AS source_delay_median_ms,
                              percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM enqueued_time - event_time) * 1000)
                                FILTER (WHERE event_time > now() - interval '24 hours' AND enqueued_time IS NOT NULL) AS source_delay_p95_ms,
                              -- the control plane's own delay, only for records stored live
                              percentile_cont(0.5)  WITHIN GROUP (ORDER BY extract(epoch FROM ingest_time - enqueued_time) * 1000)
                                FILTER (WHERE ingest_time - enqueued_time < interval '5 minutes') AS own_delay_median_ms,
                              count(*) FILTER (WHERE ingest_time - enqueued_time < interval '5 minutes') AS own_delay_samples
                       FROM canonical_event GROUP BY plane""")
        stats = {r["plane"]: r for r in rows(cur)}
        cur.execute("SELECT plane, source_table, count(*) AS n FROM canonical_event GROUP BY 1, 2 ORDER BY 3 DESC")
        by_table = rows(cur)
        cur.execute("SELECT count(*) FROM raw_event")
        raw_n = cur.fetchone()[0]
    planes = []
    for key in PLANES:
        s, st = states.get(key, {}), stats.get(key, {})
        p = {"plane": key, "name": PLANE_NAMES[key], **{k: s.get(k) for k in ("last_poll", "status", "error", "records_seen", "last_enqueued_time")}, **st}
        p["state"] = plane_state(p, now) if s else "not started"
        planes.append(p)
    extra = {k: {"status": v["status"], "error": v["error"], "last_poll": v["last_poll"], "records_seen": v["records_seen"]}
             for k, v in states.items() if k not in PLANES}
    return out({"planes": planes, "byTable": by_table, "rawRecords": raw_n, "extraSources": extra})


def principal(request):
    h = request.headers
    ip = (h.get("x-forwarded-for") or (request.client.host if request.client else "") or "").split(",")[0].strip()
    ip = re.sub(r":\d+$", "", ip) if ip.count(":") == 1 else ip
    return h.get("x-ms-client-principal-name") or "(no sign-in header)", h.get("x-ms-client-principal-id"), ip


def categorize(path):
    if path.startswith("/api/event/"):
        return "view-record", path.rsplit("/", 1)[-1]
    if path.startswith("/api/copilot/"):
        return "view-content", None
    return CATEGORY.get(path), None


def write_access(row):
    with db.connect(autocommit=True) as conn:
        conn.execute("""INSERT INTO access_log (user_name, user_id, client_ip, method, path, category, query, target, rows_returned, status, duration_ms, sampled)
                        VALUES (%(user)s, %(uid)s, %(ip)s, %(method)s, %(path)s, %(category)s, %(query)s, %(target)s, %(rows)s, %(status)s, %(ms)s, %(sampled)s)""", row)


@app.middleware("http")
async def access_log(request: Request, call_next):
    path = request.url.path
    category, target = categorize(path)
    if category is None:
        return await call_next(request)
    start = time.time()
    user, uid, ip = principal(request)
    sampled = category in ("summary", "open-ui") or request.headers.get("x-rcp-auto") == "1"
    if sampled:
        key = (user, path)
        if time.time() - _last_sample.get(key, 0) < SAMPLE_SECONDS:
            return await call_next(request)
        _last_sample[key] = time.time()
    qs = request.url.query
    row = {"user": user, "uid": uid, "ip": ip, "method": request.method, "path": path, "category": category, "query": qs[:500] or None,
           "target": target or request.query_params.get("agent_id") or request.query_params.get("request_id") or None, "rows": None, "status": None, "ms": None, "sampled": sampled}
    global _log_failures
    if path.startswith(STRICT):
        # Written before the work is done: if the row cannot be written, nothing is returned or started.
        try:
            await run_in_threadpool(write_access, row)
        except Exception as e:
            _log_failures += 1
            print("access log write failed:", type(e).__name__, str(e)[:200], flush=True)
            return JSONResponse({"error": "access log unavailable; request refused"}, status_code=503)
        return await call_next(request)
    response = await call_next(request)
    row.update(rows=getattr(request.state, "rows", None), status=response.status_code, ms=int((time.time() - start) * 1000))
    try:
        await run_in_threadpool(write_access, row)
    except Exception as e:
        _log_failures += 1
        print("access log write failed:", type(e).__name__, str(e)[:200], flush=True)
    return response


@app.get("/api/access-log")
def access_log_view(request: Request, user: str = "", category: str = "", hours: int = Query(24, ge=1, le=24 * 90), limit: int = Query(200, ge=1, le=1000)):
    """Who used the control plane, newest first. Opening it is itself logged."""
    name, uid, _ = principal(request)
    if AUDITORS and name.lower() not in AUDITORS and (uid or "").lower() not in AUDITORS:
        raise HTTPException(403, "not an auditor")
    where, args = ["at > now() - make_interval(hours => %s)"], [hours]
    if user:
        where.append("user_name ILIKE %s"); args.append(f"%{user}%")
    if category:
        where.append("category = %s"); args.append(category)
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT id, at, user_name, client_ip, method, path, category, query, target, rows_returned, status, duration_ms, sampled "
                    f"FROM access_log WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT %s", args + [limit])
        items = rows(cur)
        cur.execute("""SELECT user_name, count(*) AS requests, count(*) FILTER (WHERE category = 'view-record') AS records_opened,
                              count(*) FILTER (WHERE category = 'view-content') AS copilot_viewed,
                              max(at) AS last_seen FROM access_log WHERE at > now() - make_interval(hours => %s) GROUP BY 1 ORDER BY 2 DESC""", (hours,))
        users = rows(cur)
    return out({"hours": hours, "users": users, "items": items, "writeFailuresSinceStart": _log_failures})


@app.get("/api/events")
def events(request: Request, agent: bool = False, q: str = "", table: str = "", plane: str = "", agent_id: str = "", limit: int = Query(200, ge=1, le=1000)):
    where, args = ["TRUE"], []
    if plane:
        where.append("plane = %s"); args.append(plane)
    if agent:
        where.append("is_agent")
    if table:
        where.append("source_table = %s"); args.append(table)
    if agent_id:
        where.append("agent_id = %s"); args.append(agent_id)
    if q:
        where.append("(summary ILIKE %s OR actor ILIKE %s OR agent_id ILIKE %s OR operation ILIKE %s OR correlation_id ILIKE %s OR invocation_id ILIKE %s)")
        args += [f"%{q}%"] * 6
    sql = f"SELECT {COLUMNS} FROM canonical_event WHERE {' AND '.join(where)} ORDER BY event_time DESC NULLS LAST LIMIT %s"
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute(sql, args + [limit])
        result = rows(cur)
    request.state.rows = len(result)
    return out(result)


def content_of(raw):
    """The text a person typed, what came back and the tool arguments, from a stored span (OpenTelemetry GenAI attributes). Empty when
    the content was not stored (RCP_STORE_CONTENT is off)."""
    if (raw or {}).get("_source") in ("copilotInteraction", "copilotStudioTranscript"):
        from adapters.copilot.mapping import text_of
        text = text_of(raw)
        if not text:
            return None
        if raw["_source"] == "copilotStudioTranscript":
            kind = "input" if ((raw.get("activity") or {}).get("from") or {}).get("role") == 1 else "output"
            return {kind: [{"role": "user" if kind == "input" else "agent", "text": text[:4000]}]}
        kind = "input" if raw.get("interactionType") == "userPrompt" else "output"
        return {kind: [{"role": "user" if kind == "input" else "copilot", "text": text[:4000]}]}
    p = (raw or {}).get("Properties") if "Properties" in (raw or {}) else (raw or {}).get("properties")
    if isinstance(p, str):
        try:
            p = json.loads(p)
        except ValueError:
            p = {}
    if not isinstance(p, dict):
        return None

    def messages(v):
        try:
            data = json.loads(v) if isinstance(v, str) else v
        except ValueError:
            return [{"role": "?", "text": str(v)[:4000]}]
        out = []
        for m in data if isinstance(data, list) else [data]:
            if isinstance(m, dict):
                parts = m.get("parts") or []
                text = " ".join(str(x.get("content", "")) for x in parts if isinstance(x, dict)) if parts else str(m.get("content", ""))
                out.append({"role": m.get("role", "?"), "text": text[:4000]})
        return out

    result = {k: messages(p[key]) for k, key in (("input", "gen_ai.input.messages"), ("output", "gen_ai.output.messages")) if p.get(key)}
    if p.get("gen_ai.tool.call.arguments"):
        result["toolArguments"] = str(p["gen_ai.tool.call.arguments"])[:2000]
    return result or None


@app.get("/api/event/{event_id}")
def event(request: Request, event_id: str):
    if not re.fullmatch(r"[0-9a-f]{40}", event_id):
        raise HTTPException(400, "bad id")
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {COLUMNS} FROM canonical_event WHERE event_id = %s", (event_id,))
        c = rows(cur)
        if not c:
            raise HTTPException(404, "not found")
        cur.execute("SELECT payload FROM raw_event WHERE raw_id = %s", (event_id,))
        raw = cur.fetchone()
    request.state.rows = 1
    return out({"canonical": c[0], "raw": raw[0] if raw else None, "content": content_of(raw[0] if raw else None)})


@app.get("/api/copilot/requests")
def copilot_requests(request: Request, hours: int = Query(48, ge=1, le=24 * 30), source: str = "", q: str = "", limit: int = Query(200, ge=1, le=500)):
    """One row per Copilot request (Microsoft 365 Copilot and Copilot Studio), with the prompt and answer text when content storage is on."""
    with db.connect() as conn:
        result = copilot_mod.requests(conn, hours, source, q, limit)
    request.state.rows = len(result)
    return out(result)


@app.get("/api/copilot/request")
def copilot_request(request: Request, source_table: str, conversation_id: str = "", request_id: str = ""):
    """One Copilot request in full: prompt, answer, every step in time order, and the Purview audit records of the same conversation."""
    with db.connect() as conn:
        result = copilot_mod.request_detail(conn, source_table, conversation_id, request_id)
    if result is None:
        raise HTTPException(404, "not found")
    request.state.rows = 1
    return out(result)


@app.get("/api/agents")
def agents():
    """Agent identities seen in any plane, with the planes that hold records for each. The start of the coverage view."""
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT agent_id, array_agg(DISTINCT plane ORDER BY plane) AS planes, count(*) AS records, max(event_time) AS last_event,
                              (array_agg(coalesce(resource, actor) ORDER BY (plane = 'inventory') DESC, event_time DESC)
                                 FILTER (WHERE coalesce(resource, actor) IS NOT NULL))[1] AS label
                       FROM canonical_event WHERE agent_id IS NOT NULL AND agent_id ~ '^[0-9a-f-]{36}$'
                       GROUP BY agent_id ORDER BY count(DISTINCT plane) DESC, max(event_time) DESC NULLS LAST LIMIT 200""")
        return out(rows(cur))


@app.get("/api/coverage")
def coverage(agent_id: str):
    """For one agent identity: what each plane holds, the first and last record, and the delays. The evidence for a transaction."""
    if not re.fullmatch(r"[0-9a-f-]{36}", agent_id):
        raise HTTPException(400, "bad id")
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT plane, count(*) AS records, min(event_time) AS first_event, max(event_time) AS last_event,
                              string_agg(DISTINCT source_table, ', ') AS sources,
                              percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM enqueued_time - event_time) * 1000)
                                FILTER (WHERE enqueued_time IS NOT NULL) AS source_delay_median_ms,
                              percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE latency_ms IS NOT NULL) AS stored_delay_median_ms
                       FROM canonical_event WHERE agent_id = %s GROUP BY plane""", (agent_id,))
        by_plane = {r["plane"]: r for r in rows(cur)}
    return out({"agentId": agent_id, "planes": [{"plane": k, "name": PLANE_NAMES[k], **by_plane.get(k, {"records": 0})} for k in PLANES]})


JOIN_TARGET = float(os.environ.get("RCP_JOIN_TARGET", "0.95"))


@app.get("/api/estate")
def estate_view(request: Request, days: int = Query(30, ge=1, le=365)):
    """Every agent the planes know about, merged from the registry, Defender inventory, activity and local-agent evidence."""
    with db.connect() as conn:
        result = estate_mod.estate(conn, days)
    request.state.rows = len(result)
    return out(result)


def approved_rows(conn, list_id=None):
    with conn.cursor() as cur:
        if list_id is None:
            cur.execute("SELECT list_id FROM approved_list ORDER BY list_id DESC LIMIT 1")
            r = cur.fetchone()
            list_id = r[0] if r else None
        if list_id is None:
            return None, []
        cur.execute("SELECT list_id, name, source, loaded_by, loaded_at, row_count FROM approved_list WHERE list_id = %s", (list_id,))
        meta = rows(cur)
        cur.execute("SELECT agent_id, name, blueprint_id, platform, owner, sponsor, approval_status, notes FROM approved_agent WHERE list_id = %s ORDER BY row_no", (list_id,))
        return (meta[0] if meta else None), rows(cur)


@app.get("/api/reconcile")
def reconcile_view(request: Request, list_id: int = None):
    """The approved-agent list against the estate: shadow agents, missing agents and attribute mismatches."""
    with db.connect() as conn:
        meta, listed = approved_rows(conn, list_id)
        if meta is None:
            return out({"list": None, "message": "No approved-agent list is loaded. Load one with infra/load-seed.py."})
        result = reconcile_mod.reconcile(estate_mod.estate(conn), listed)
    request.state.rows = len(result["findings"])
    return out({"list": meta, **result})


@app.get("/api/runs")
def runs_view():
    """Scripted runs: the ground truth the transaction correlation is checked against."""
    with db.connect() as conn:
        return out(correlate.runs(conn))


@app.get("/api/transactions")
def transactions_view(request: Request, run_id: str = "", hours: int = Query(48, ge=1, le=24 * 30)):
    """Transactions (one agent session each) and which planes hold records for them, with how each was matched."""
    with db.connect() as conn:
        items = correlate.transactions(conn, run_id or None, hours)
    for it in items:
        for p in it["planes"].values():
            p.pop("ids", None)      # the detail call returns the records; keep the list small
    request.state.rows = len(items)
    return out({"runId": run_id or None, "summary": correlate.summarize(items, JOIN_TARGET), "items": items})


@app.get("/api/transaction")
def transaction_view(request: Request, session_id: str, run_id: str = ""):
    """One transaction: the matched records from every plane in time order, each with the way it was matched."""
    with db.connect() as conn:
        found = [t for t in correlate.transactions(conn, run_id or None, 24 * 30) if t["session_id"] == session_id]
        if not found:
            raise HTTPException(404, "unknown session")
        tx = found[0]
        wanted = {i: (p, plane) for plane, p in tx["planes"].items() for i in p.get("ids", [])}
        with conn.cursor() as cur:
            cur.execute(f"SELECT {COLUMNS} FROM canonical_event WHERE event_id = ANY(%s) ORDER BY event_time", (list(wanted),))
            records = rows(cur)
    for r in records:
        r["matched_by"] = wanted[r["event_id"]][0]["match"]
        r["matched_via"] = wanted[r["event_id"]][0].get("via")
    for p in tx["planes"].values():
        p.pop("ids", None)
    request.state.rows = len(records)
    return out({"transaction": tx, "records": records})


@app.post("/api/remap")
def remap(plane: str = "entra"):
    """Rebuild a plane's canonical rows from its raw rows (after a mapping change). Runs in the background."""
    import threading
    if plane not in PLANES:
        raise HTTPException(400, "unknown plane")
    threading.Thread(target=lambda: common.remap(plane), daemon=True, name="remap").start()
    return out({"started": True, "plane": plane})


@app.get("/api/volumes")
def volumes():
    """Numbers for sizing: records and stored bytes per source over the last 24 hours, and table sizes."""
    with db.connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT c.plane, c.source_table, count(*) AS records, sum(pg_column_size(r.payload))::bigint AS raw_bytes
                       FROM canonical_event c JOIN raw_event r ON r.raw_id = c.raw_ref
                       WHERE c.event_time > now() - interval '24 hours' GROUP BY 1, 2 ORDER BY 3 DESC""")
        by_source = rows(cur)
        cur.execute("""SELECT pg_database_size(current_database())::bigint AS database_bytes,
                              pg_total_relation_size('raw_event')::bigint AS raw_table_bytes,
                              pg_total_relation_size('canonical_event')::bigint AS canonical_table_bytes""")
        sizes = rows(cur)[0]
    return out({"last24h": by_source, "sizes": sizes})


@app.get("/api/healthz")
def healthz():
    return {"ok": True}


@app.get("/")
def index():
    # No cache: the page is small, and a stale copy after an update shows old labels against a new API.
    return FileResponse(os.path.join(HERE, "static", "index.html"), headers={"Cache-Control": "no-store"})


app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")
