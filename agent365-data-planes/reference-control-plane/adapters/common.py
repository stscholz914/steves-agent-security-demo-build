"""Shared adapter framework (Stage C).

Every plane follows the same contract: read from a source, keep the record unaltered in the raw store, map it to the
common envelope for the canonical store. Only the source and the mapping differ. A plane's mapping lives in
adapters/<plane module>/mapping.py and exposes to_canonical(record, raw_id, enqueued_time, ingest_time) -> dict | None.
"""
import datetime as dt
import hashlib
import importlib
import json
import os
import threading
import time

from psycopg.types.json import Jsonb

from adapters import db

# plane name -> module under adapters/
PLANE_MODULES = {"entra": "entra", "execution": "execution", "security": "defender", "compliance": "purview", "inventory": "registry"}

CANON_COLS = ["event_id", "plane", "source_table", "event_time", "source_time", "enqueued_time", "ingest_time", "latency_ms",
              "tenant_id", "agent_id", "blueprint_id", "agent_type", "user_id", "conversation_id", "invocation_id", "correlation_id",
              "resource", "action", "operation", "outcome", "severity", "label", "actor", "summary", "is_agent", "raw_ref", "ids"]
RAW_SQL = """INSERT INTO raw_event (raw_id, plane, source_table, enqueued_time, ingest_time, payload)
             VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (raw_id) DO NOTHING"""
CANON_SQL = (f"INSERT INTO canonical_event ({', '.join(CANON_COLS)}) VALUES ({', '.join(['%s'] * len(CANON_COLS))}) "
             "ON CONFLICT (event_id) DO NOTHING")
STATE_SQL = """INSERT INTO adapter_state (plane, last_enqueued_time, last_poll, status, error, records_seen)
               VALUES (%s, %s, now(), %s, %s, %s)
               ON CONFLICT (plane) DO UPDATE SET
                 last_enqueued_time = GREATEST(adapter_state.last_enqueued_time, EXCLUDED.last_enqueued_time),
                 last_poll = now(), status = EXCLUDED.status, error = EXCLUDED.error,
                 records_seen = adapter_state.records_seen + EXCLUDED.records_seen"""
POLL_SQL = """INSERT INTO adapter_state (plane, last_poll, status) VALUES (%s, now(), 'delivering')
              ON CONFLICT (plane) DO UPDATE SET last_poll = now()"""


def mapper_for(plane):
    return importlib.import_module(f"adapters.{PLANE_MODULES[plane]}.mapping").to_canonical


def redactor_for(plane):
    """A plane's mapping module may define redact(record), applied to a record before it is keyed and stored: it drops content (prompts,
    answers, tool arguments) and gives IDs that change on every read a stable value, so the same record is not stored twice."""
    return getattr(importlib.import_module(f"adapters.{PLANE_MODULES[plane]}.mapping"), "redact", None)


def raw_id_for(plane, record):
    return hashlib.sha1((plane + json.dumps(record, sort_keys=True, default=str)).encode()).hexdigest()


def skip_set(plane):
    """Sources to leave out of the store: RCP_SKIP_SOURCES applies to every plane, RCP_SKIP_<PLANE> to one."""
    names = os.environ.get("RCP_SKIP_SOURCES", "") + "," + os.environ.get(f"RCP_SKIP_{plane.upper()}", "")
    return {s.strip() for s in names.split(",") if s.strip()}


def store(plane, items):
    """Write [(record, enqueued_time)] in one transaction. Returns the number of records mapped."""
    now = dt.datetime.now(dt.timezone.utc)
    mapper, skip, redact = mapper_for(plane), skip_set(plane), redactor_for(plane)
    raws, cans = [], []
    for rec, enq in items:
        if not isinstance(rec, dict):
            continue
        if redact:
            rec = redact(rec)
        rid = raw_id_for(plane, rec)
        c = mapper(rec, rid, enq, now)
        if c is None or c.get("source_table") in skip:
            continue
        raws.append((rid, plane, c["source_table"], enq, now, Jsonb(rec)))
        cans.append(tuple(Jsonb(c[k]) if k == "ids" and c.get(k) is not None else c.get(k) for k in CANON_COLS))
    if not raws:
        return 0
    with db.connect() as conn, conn.cursor() as cur:
        cur.executemany(RAW_SQL, raws)
        cur.executemany(CANON_SQL, cans)
        conn.commit()
    return len(raws)


def set_state(plane, last_enqueued, status, error=None, seen=0):
    try:
        with db.connect(autocommit=True) as conn:
            conn.execute(STATE_SQL, (plane, last_enqueued, status, error, seen))
    except Exception:
        pass


def touch(plane):
    """An empty poll: alive and up to date. Update only the poll time, never the status."""
    try:
        with db.connect(autocommit=True) as conn:
            conn.execute(POLL_SQL, (plane,))
    except Exception:
        pass


def start_position(plane, lookback_hours):
    try:
        with db.connect() as conn:
            row = conn.execute("SELECT last_enqueued_time FROM adapter_state WHERE plane = %s", (plane,)).fetchone()
        if row and row[0]:
            return row[0] - dt.timedelta(minutes=2)   # a small overlap; duplicates are ignored by key
    except Exception:
        pass
    return dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=lookback_hours)


def records_from_body(text):
    """Event Hub bodies differ by exporter: {"records": [...]}, a JSON array, one object, or JSON lines."""
    text = (text or "").strip()
    if not text:
        return []
    try:
        obj = json.loads(text)
    except ValueError:
        out = []
        for line in text.splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out
    if isinstance(obj, dict) and isinstance(obj.get("records"), list):
        return obj["records"]
    return obj if isinstance(obj, list) else [obj]


def credential():
    from azure.identity import AzureCliCredential, ManagedIdentityCredential
    if os.environ.get("IDENTITY_ENDPOINT"):
        return ManagedIdentityCredential()
    return AzureCliCredential(tenant_id=os.environ.get("RCP_TENANT_ID") or None)


def run_eventhub(plane, hub, namespace, group, stop, lookback_hours=24):
    """Read one Event Hub through its own consumer group and store what arrives."""
    from azure.eventhub import EventHubConsumerClient
    while not stop.is_set():
        try:
            client = EventHubConsumerClient(namespace, hub, group, credential=credential())

            def on_batch(ctx, events):
                if not events:
                    touch(plane)
                    return
                batch, last = [], None
                for ev in events:
                    for rec in records_from_body(ev.body_as_str()):
                        batch.append((rec, ev.enqueued_time))
                    last = ev.enqueued_time
                try:
                    set_state(plane, last, "delivering", None, store(plane, batch))
                except Exception as e:  # keep the stream alive; the next batch retries from the stored position
                    set_state(plane, None, "error", str(e)[:300])

            with client:
                client.receive_batch(on_event_batch=on_batch, max_batch_size=100, max_wait_time=15,
                                     starting_position=start_position(plane, lookback_hours))
        except Exception as e:
            set_state(plane, None, "error", str(e)[:300])
            time.sleep(15)


def run_poller(plane, fetch, interval, stop, on_error=None):
    """Poll a source. fetch() returns [(record, enqueued_time)]. A failure is shown as the plane's error and retried."""
    while not stop.is_set():
        try:
            items = fetch() or []
            n = store(plane, items) if items else 0
            if n:
                set_state(plane, None, "delivering", None, n)
            else:
                touch(plane)
        except Exception as e:
            if on_error:
                on_error()   # forget what was marked as seen, so the next poll fetches it again
            set_state(plane, None, "error", str(e)[:300])
        stop.wait(interval)


def remap(plane, batch_size=500):
    """Rebuild a plane's canonical rows from its raw rows after a mapping change. Updates only (the app role has no delete)."""
    mapper = mapper_for(plane)
    update_cols = [c for c in CANON_COLS if c not in ("event_id", "ingest_time")]
    sql = (f"INSERT INTO canonical_event ({', '.join(CANON_COLS)}) VALUES ({', '.join(['%s'] * len(CANON_COLS))}) "
           f"ON CONFLICT (event_id) DO UPDATE SET {', '.join(f'{c} = EXCLUDED.{c}' for c in update_cols)}")
    done, last = 0, ""
    while True:
        with db.connect() as conn:
            rows = conn.execute("SELECT raw_id, enqueued_time, ingest_time, payload FROM raw_event WHERE plane = %s AND raw_id > %s "
                                "ORDER BY raw_id LIMIT %s", (plane, last, batch_size)).fetchall()
            if not rows:
                break
            cans = []
            for rid, enq, ing, payload in rows:
                c = mapper(payload, rid, enq, ing)
                if c:
                    cans.append(tuple(Jsonb(c[k]) if k == "ids" and c.get(k) is not None else c.get(k) for k in CANON_COLS))
            with conn.cursor() as cur:
                cur.executemany(sql, cans)
            conn.commit()
        done += len(rows)
        last = rows[-1][0]
    return done


def start_planes(planes, config):
    """Start the adapters named in `planes`. `config` holds hub names, namespace and poller settings. Returns the stop event."""
    stop = threading.Event()
    ns = config.get("namespace", "")
    group = config.get("group", "rcp-adapter")
    for plane in planes:
        if plane in ("entra", "security", "execution"):
            if plane == "entra" and os.environ.get("RCP_ENTRA_SOURCE", "eventhub").strip().lower() == "loganalytics":
                # The Log Analytics route: read the Entra tables of a Log Analytics workspace (adapters/entra/loganalytics.py).
                from adapters.entra import loganalytics as la
                if la.WORKSPACE:
                    threading.Thread(target=run_poller, args=("entra", la.fetch, la.INTERVAL, stop), daemon=True, name="entra-loganalytics").start()
                else:
                    set_state("entra", None, "error", "RCP_ENTRA_SOURCE is loganalytics but RCP_ENTRA_WORKSPACE_ID is empty")
                continue
            hub = config["hubs"].get(plane)
            if not hub:
                set_state(plane, None, "error", "no Event Hub configured for this plane")
                continue
            threading.Thread(target=run_eventhub, args=(plane, hub, ns, group, stop), daemon=True, name=f"{plane}-adapter").start()
            if plane == "security" and os.environ.get("RCP_DEFENDER_HUNTING", "true").lower() == "true":
                # The streaming setting does not carry the agent inventory; read it through advanced hunting as well.
                from adapters.defender import poller as h
                threading.Thread(target=run_poller, args=("security", h.fetch, h.INTERVAL, stop), daemon=True, name="security-hunting").start()
        elif plane == "compliance":
            from adapters.purview import poller as p
            threading.Thread(target=run_poller, args=("compliance", p.fetch, p.INTERVAL, stop, p.reset), daemon=True, name="compliance-adapter").start()
            from adapters.copilot import poller as cp
            if cp.enabled():
                threading.Thread(target=run_poller, args=("compliance", cp.fetch, cp.INTERVAL, stop), daemon=True, name="copilot-interactions").start()
            from adapters.copilot import studio as cs
            if cs.enabled():
                threading.Thread(target=run_poller, args=("compliance", cs.fetch, cs.INTERVAL, stop), daemon=True, name="copilot-studio").start()
        elif plane == "inventory":
            from adapters.registry import poller as g
            threading.Thread(target=run_poller, args=("inventory", g.fetch, g.INTERVAL, stop), daemon=True, name="inventory-adapter").start()
    return stop
