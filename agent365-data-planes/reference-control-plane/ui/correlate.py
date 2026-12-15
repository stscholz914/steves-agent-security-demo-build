"""Correlation service: follow one transaction across the five planes.

A transaction is one agent session (what the agent stamps as the session or conversation ID on every span). The service does
not deduplicate or merge records; it only finds, for each session, which stored records belong to it and says HOW they were
matched, because the strength of the match is the finding:

  exact       the same identifier appears in both records
                plane 2 spans      session ID and trace ID
                plane 4 Purview    same session ID and trace ID (SessionIdentity, TraceId)
                plane 1 Entra      the sign-in's correlationId equals the token correlation ID the agent sent as
                                   client-request-id and stamped on its spans (only for an agent that does this)
  agent+time  same agent identity, and the record falls in the window where it can belong (a sign-in that opened the
              token the agent used: before the first span, within the token's lifetime)
  agent       same agent identity, a state snapshot with no activity time (Defender inventory, registry)
  none        nothing found

Everything is computed from the canonical store at request time, so a late record (Purview can be hours late) joins the
next time the page is read.
"""
import datetime as dt

TOKEN_WINDOW = dt.timedelta(minutes=95)     # an agent token lives about an hour; keep slack
SIGNIN_SLACK = dt.timedelta(seconds=30)     # a sign-in is logged a moment before the first span, clocks differ a little
PLANES = ["entra", "execution", "security", "compliance", "inventory"]
JOINED = ("exact", "agent+time", "agent")


def _rows(cur):
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _t(v):
    return v if isinstance(v, dt.datetime) or v is None else dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def discover(conn, hours=48, limit=500):
    """Sessions seen in the execution plane (spans), newest first."""
    with conn.cursor() as cur:
        cur.execute("""SELECT conversation_id AS session_id,
                              array_remove(array_agg(DISTINCT agent_id), NULL) AS agents,
                              array_remove(array_agg(DISTINCT invocation_id), NULL) AS traces,
                              min(event_time) AS first_event, max(event_time) AS last_event, count(*) AS spans,
                              count(*) FILTER (WHERE outcome = 'failure') AS failed_spans,
                              array_remove(array_agg(DISTINCT resource) FILTER (WHERE operation = 'execute_tool'), NULL) AS tools,
                              (array_remove(array_agg(DISTINCT ids->>'tokenCorrelationId'), NULL))[1] AS token_correlation_id,
                              (array_remove(array_agg(DISTINCT ids->>'txId'), NULL))[1] AS tx_id,
                              (array_remove(array_agg(DISTINCT user_id), NULL))[1] AS user_id
                       FROM canonical_event WHERE plane = 'execution' AND conversation_id IS NOT NULL AND event_time > now() - make_interval(hours => %s)
                       GROUP BY conversation_id ORDER BY max(event_time) DESC LIMIT %s""", (hours, limit))
        return _rows(cur)


def scripted(conn, run_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM scripted_transaction WHERE run_id = %s ORDER BY started_at, tx_id", (run_id,))
        return _rows(cur)


def runs(conn):
    with conn.cursor() as cur:
        cur.execute("""SELECT r.run_id, r.description, r.agent_id, r.registered_at, count(t.tx_id) AS transactions
                       FROM scripted_run r LEFT JOIN scripted_transaction t USING (run_id) GROUP BY r.run_id ORDER BY r.registered_at DESC""")
        return _rows(cur)


def link(conn, items):
    """items: [{session_id, agent_id, token_correlation_id, start, end, traces, ...}]. Adds .planes to each and returns the list."""
    if not items:
        return items
    sessions = [i["session_id"] for i in items]
    agents = sorted({i["agent_id"] for i in items if i.get("agent_id")})
    starts = [i["start"] for i in items if i.get("start")]
    ends = [i["end"] for i in items if i.get("end")]
    lo, hi = (min(starts) - TOKEN_WINDOW if starts else None), (max(ends) + dt.timedelta(minutes=5) if ends else None)
    with conn.cursor() as cur:
        cur.execute("""SELECT event_id, event_time, conversation_id, invocation_id, operation, resource, outcome, agent_id FROM canonical_event
                       WHERE plane = 'execution' AND conversation_id = ANY(%s)""", (sessions,))
        spans = _rows(cur)
        cur.execute("""SELECT event_id, event_time, conversation_id, invocation_id, operation, resource, outcome FROM canonical_event
                       WHERE plane = 'compliance' AND conversation_id = ANY(%s) AND source_table = 'Agent365'""", (sessions,))
        audit = _rows(cur)
        signins = []
        if agents and lo:
            cur.execute("""SELECT event_id, event_time, agent_id, correlation_id, resource, outcome FROM canonical_event
                           WHERE plane = 'entra' AND action = 'sign-in' AND agent_id = ANY(%s) AND event_time BETWEEN %s AND %s
                           ORDER BY event_time""", (agents, lo, hi))
            signins = _rows(cur)
        snaps = {"security": [], "inventory": []}
        if agents:
            cur.execute("""SELECT plane, event_id, event_time, agent_id, source_table, outcome, ingest_time FROM canonical_event
                           WHERE plane IN ('security', 'inventory') AND agent_id = ANY(%s) AND source_table IN ('AgentsInfo', 'AIAgentsInfo', 'agentIdentity', 'agentPackage')
                           ORDER BY coalesce(event_time, ingest_time)""", (agents,))
            for r in _rows(cur):
                snaps[r["plane"]].append(r)
    by_session = {}
    for r in spans:
        by_session.setdefault(r["conversation_id"], {"spans": [], "audit": []})["spans"].append(r)
    for r in audit:
        by_session.setdefault(r["conversation_id"], {"spans": [], "audit": []})["audit"].append(r)

    for it in items:
        sid, agent = it["session_id"], it.get("agent_id")
        got = by_session.get(sid, {"spans": [], "audit": []})
        planes = {}
        # Plane 2: the spans carry the session ID.
        sp = got["spans"]
        planes["execution"] = {"match": "exact" if sp else "none", "records": len(sp), "ids": [r["event_id"] for r in sp][:60],
                               "via": "session ID and trace ID" if sp else None}
        # Plane 4: Purview records name the same session and trace. Each turn writes an invoke and a tool record.
        turns = len({r["invocation_id"] for r in sp if r["invocation_id"]})
        expected = turns * 2 if turns else None
        au = got["audit"]
        match = "none" if not au else ("exact" if expected is None or len(au) >= expected else "partial")
        planes["compliance"] = {"match": match, "records": len(au), "expected": expected, "ids": [r["event_id"] for r in au][:60],
                                "via": "session ID and trace ID" if au else None}
        # Plane 1: an exact match on the token correlation ID, else the sign-in that opened the token used for this transaction.
        start, end = it.get("first_span") or it.get("start"), it.get("end")
        cands = [s for s in signins if s["agent_id"] == agent]
        exact = [s for s in cands if it.get("token_correlation_id") and s["correlation_id"] == it["token_correlation_id"]]
        if exact:
            planes["entra"] = {"match": "exact", "records": len(exact), "ids": [s["event_id"] for s in exact], "via": "correlationId = client-request-id",
                               "delayToSpanMs": int((start - exact[0]["event_time"]).total_seconds() * 1000) if start else None}
        else:
            before = [s for s in cands if start and s["event_time"] <= start + SIGNIN_SLACK and start - s["event_time"] <= TOKEN_WINDOW]
            # Prefer the sign-in for the observability resource, then the closest one before the first span.
            before.sort(key=lambda s: ("bservab" not in (s["resource"] or ""), start - s["event_time"]))
            if before:
                s = before[0]
                planes["entra"] = {"match": "agent+time", "records": 1, "ids": [s["event_id"]], "via": "agent identity, latest sign-in before the first span",
                                   "delayToSpanMs": int((start - s["event_time"]).total_seconds() * 1000), "alternatives": len(before) - 1}
            else:
                planes["entra"] = {"match": "none", "records": 0, "ids": [], "via": None}
        # Planes 3 and 5: snapshots of the agent. No activity time, so the state at the end of the transaction is used.
        for plane in ("security", "inventory"):
            rows = [r for r in snaps[plane] if r["agent_id"] == agent]
            if rows:
                ref = end or start
                before = [r for r in rows if r["event_time"] and ref and r["event_time"] <= ref] or rows
                planes[plane] = {"match": "agent", "records": len(rows), "ids": [before[-1]["event_id"]], "via": "agent identity (state snapshot)",
                                 "state": before[-1]["outcome"], "snapshotTime": before[-1]["event_time"]}
            else:
                planes[plane] = {"match": "none", "records": 0, "ids": [], "via": None}
        it["planes"] = planes
        it["joinedPlanes"] = sum(1 for p in PLANES if planes[p]["match"] in JOINED)
        it["exactPlanes"] = sum(1 for p in PLANES if planes[p]["match"] == "exact")
        it["complete"] = it["joinedPlanes"] == 5
    return items


def transactions(conn, run_id=None, hours=48):
    """Scripted transactions of one run (ground truth), or the sessions discovered in the spans."""
    found = {d["session_id"]: d for d in discover(conn, hours)}
    items = []
    if run_id:
        for s in scripted(conn, run_id):
            d = found.pop(s["session_id"], None) or {}
            items.append({"session_id": s["session_id"], "tx_id": s["tx_id"], "scripted": True, "scenario": s["scenario"], "tool": s["tool"],
                          "agent_id": s["agent_id"], "start": s["started_at"], "end": s["ended_at"], "token_correlation_id": s["token_correlation_id"],
                          "expect_outcome": s["expect_outcome"], "turns": s["turns"], "user_id": s["user_id"] or d.get("user_id"),
                          "spans": d.get("spans", 0), "failed_spans": d.get("failed_spans", 0), "seen_token_correlation_id": d.get("token_correlation_id"),
                          "first_span": d.get("first_event")})
    else:
        for d in found.values():
            items.append({"session_id": d["session_id"], "tx_id": d["tx_id"] or d["session_id"], "scripted": False, "scenario": None,
                          "tool": ", ".join(d["tools"] or []), "agent_id": (d["agents"] or [None])[0], "start": d["first_event"], "end": d["last_event"],
                          "token_correlation_id": d["token_correlation_id"], "expect_outcome": None, "turns": len(d["traces"] or []),
                          "user_id": d["user_id"], "spans": d["spans"], "failed_spans": d["failed_spans"], "seen_token_correlation_id": d["token_correlation_id"],
                          "first_span": d["first_event"]})
    for it in items:
        it["start"], it["end"], it["first_span"] = _t(it["start"]), _t(it["end"]), _t(it.get("first_span"))
    return link(conn, items)


def summarize(items, target=0.95):
    """Join rate per plane over a set of transactions, and the gate verdict against the target."""
    n = len(items)
    per_plane = {}
    for p in PLANES:
        counts = {}
        for it in items:
            m = it["planes"][p]["match"]
            counts[m] = counts.get(m, 0) + 1
        joined = sum(counts.get(m, 0) for m in JOINED)
        per_plane[p] = {"counts": counts, "joined": joined, "joinedRate": round(joined / n, 3) if n else None,
                        "exactRate": round(counts.get("exact", 0) / n, 3) if n else None}
    # Planes 1, 2 and 4 are tested per transaction; 3 and 5 hold agent-level snapshots, so they must exist for the agent.
    gate = {p: (per_plane[p]["joinedRate"] or 0) >= target for p in PLANES}
    delays = sorted(it["planes"]["entra"].get("delayToSpanMs") for it in items if it["planes"]["entra"].get("delayToSpanMs") is not None)
    return {"transactions": n, "target": target, "planes": per_plane, "gate": gate, "passed": bool(n) and all(gate.values()),
            "complete": sum(1 for it in items if it["complete"]), "entraSignInBeforeFirstSpanMs": {"min": delays[0], "median": delays[len(delays) // 2], "max": delays[-1]} if delays else None}
