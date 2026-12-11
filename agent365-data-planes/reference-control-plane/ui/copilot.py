"""Copilot requests: one row per request, whatever the source, linked to the Purview audit record of the same conversation.

Microsoft 365 Copilot (Graph export API) returns many records for one request: the prompt, then a stream of progress and reasoning
messages, then the answer. A Copilot Studio agent's transcript has the person's message and the agent's replies. Both are grouped here
by request (the export API's requestId, or the user message a Copilot Studio reply belongs to) so a person sees what was asked, what
was answered, and how long it took.

The link to Purview is computed at read time from the canonical store, so an audit record that arrives hours late joins the next time
the view is read. It says HOW it matched:
  exact message            a message ID in the audit record is the ID of one of the export records (Microsoft 365 Copilot)
  conversation, same time  the audit record names the same conversation (the thread for Microsoft 365 Copilot, the channel conversation
                           for Copilot Studio) and was written within a few minutes of the request
  conversation             the audit record names the same conversation but not at that time (a conversation holds many requests, so
                           this narrows to the conversation, not the request)
  none                     no audit record for that conversation has arrived
A Copilot Studio transcript names the person by a hashed ID and, on the person's own messages, an object ID that the reader resolves to a
sign-in name; when there is no name, the person shown is taken from the linked audit record.
"""
import datetime as dt
import re

from adapters.copilot.mapping import text_of

SOURCES = ("CopilotInteractionExport", "CopilotStudioTranscript")
REASONING = re.compile(r"^\s*\*\*[^*\n]{2,120}\*\*\s*\n")     # Copilot's progress notes start with a bold heading
SNIP = 220
NEAR_BEFORE, NEAR_AFTER = 60, 300      # seconds around a request in which an audit record of the same conversation counts as the request's own
CANDIDATES = 1000                      # requests looked at before a search text narrows them


def _rows(cur):
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _source_name(r):
    return "Copilot Studio" if r["source_table"] == "CopilotStudioTranscript" else "Microsoft 365 Copilot"


def _answer(responses):
    """The answer is the last response with text that is not a progress note; failing that, the last response with text."""
    texts = [(r, r["text"]) for r in responses if r["text"]]
    final = [x for x in texts if not REASONING.match(x[1])]
    pick = (final or texts or [(None, None)])[-1]
    return pick


def _group(rows):
    groups = {}
    for r in rows:
        key = (r["source_table"], r["conversation_id"] or "", r["invocation_id"] or "")
        groups.setdefault(key, []).append(r)
    return groups


def _summarise(key, recs):
    recs.sort(key=lambda r: (r["event_time"] or dt.datetime.min.replace(tzinfo=dt.timezone.utc)))
    prompts = [r for r in recs if r["action"] == "prompt"]
    responses = [r for r in recs if r["action"] == "response"]
    first = recs[0]
    ans_rec, ans_text = _answer(responses)
    start = (prompts[0] if prompts else first)["event_time"]
    end = recs[-1]["event_time"]
    studied = key[0] == "CopilotStudioTranscript"
    ids = first["ids"] or {}
    ptext = prompts[0]["text"] if prompts else None
    raw_app = ids.get("channel") if studied else ids.get("appClass")
    app = raw_app.replace("IPM.SkypeTeams.Message.Copilot.", "") if raw_app else None
    return {
        "source": _source_name(first), "source_table": key[0], "conversation_id": key[1], "request_id": key[2],
        "start": start, "end": end, "took_ms": int((end - start).total_seconds() * 1000) if start and end and len(recs) > 1 else None,
        "user": ids.get("userUpn") or ((prompts[0].get("actor")) if prompts else None), "app": app,
        "has_prompt": bool(prompts), "prompt_stored": bool(ptext), "prompt": ptext, "answer": ans_text,
        "responses": len(responses), "steps": len([r for r in responses if r is not ans_rec and r["text"] and REASONING.match(r["text"])]),
        "prompt_event_id": prompts[0]["event_id"] if prompts else None, "answer_event_id": ans_rec["event_id"] if ans_rec else None,
        "event_ids": [r["event_id"] for r in recs], "interaction_ids": [str((r["ids"] or {}).get("interactionId")) for r in recs if (r["ids"] or {}).get("interactionId")],
        "agent_id": first.get("agent_id"), "agent": (ids.get("botName") or first.get("resource")) if studied else None,
    }


def _fetch(conn, hours, limit_rows, conversation=None, request_id=None, source=None):
    where, args = ["e.plane = 'compliance'", "e.source_table = ANY(%s)", "e.event_time > now() - make_interval(hours => %s)"], [list(SOURCES), hours]
    if conversation:
        where.append("e.conversation_id = %s"); args.append(conversation)
    elif conversation == "":
        where.append("e.conversation_id IS NULL")
    if request_id:
        where.append("e.invocation_id = %s"); args.append(request_id)
    elif request_id == "":
        where.append("e.invocation_id IS NULL")
    if source:
        where.append("e.source_table = %s"); args.append(source)
    # The same message can be stored more than once (an earlier version of the poller kept a copy on every read, because the export API
    # renames an attachment each time). Keep the newest copy of each message.
    with conn.cursor() as cur:
        cur.execute(f"""SELECT * FROM (
                          SELECT DISTINCT ON (e.source_table, coalesce(e.conversation_id, ''), coalesce(e.ids->>'interactionId', e.ids->>'activityId', e.event_id))
                                 e.event_id, e.event_time, e.source_table, e.action, e.conversation_id, e.invocation_id, e.actor, e.resource, e.agent_id, e.ids, r.payload
                          FROM canonical_event e JOIN raw_event r ON r.raw_id = e.raw_ref WHERE {' AND '.join(where)}
                          ORDER BY e.source_table, coalesce(e.conversation_id, ''), coalesce(e.ids->>'interactionId', e.ids->>'activityId', e.event_id), e.ingest_time DESC
                        ) d ORDER BY d.event_time DESC LIMIT %s""", args + [limit_rows])
        rows = _rows(cur)
    for r in rows:
        r["text"] = text_of(r.pop("payload") or {})
    return rows


def _audit(conn, conversations):
    if not conversations:
        return {}
    with conn.cursor() as cur:
        cur.execute("""SELECT e.event_id, e.event_time, e.conversation_id, e.summary, e.actor, e.agent_id, e.ids,
                              r.payload->'CopilotEventData'->'Messages' AS messages
                       FROM canonical_event e JOIN raw_event r ON r.raw_id = e.raw_ref
                       WHERE e.plane = 'compliance' AND e.operation = 'CopilotInteraction' AND e.conversation_id = ANY(%s) ORDER BY e.event_time""",
                    (list(conversations),))
        by_conv = {}
        for r in _rows(cur):
            msgs = [m for m in (r.pop("messages") or []) if isinstance(m, dict)]
            # What the audit record says was said: how many prompt and how many response messages it lists (unknown when it lists none).
            r["prompts"] = sum(1 for m in msgs if m.get("isPrompt") or m.get("IsPrompt")) if msgs else None
            r["responses"] = len(msgs) - r["prompts"] if msgs else None
            by_conv.setdefault(r["conversation_id"], []).append(r)
    return by_conv


def _brief(a):
    return {"event_id": a["event_id"], "event_time": a["event_time"], "summary": a["summary"], "actor": a["actor"],
            "prompts": a.get("prompts"), "responses": a.get("responses"), "agent": (a.get("ids") or {}).get("agentName")}


def _link(summary, audit_by_conv):
    cands = audit_by_conv.get(summary["conversation_id"], [])
    if not cands:
        return {"match": "none", "records": []}
    mine = set(summary["interaction_ids"])
    exact = [a for a in cands if mine & {str(m) for m in ((a["ids"] or {}).get("messageIds") or [])}]
    if exact:
        return {"match": "exact message", "records": [_brief(a) for a in exact]}
    start, end = summary["start"], summary["end"]
    if start and end:
        lo, hi = start - dt.timedelta(seconds=NEAR_BEFORE), end + dt.timedelta(seconds=NEAR_AFTER)
        near = [a for a in cands if a["event_time"] and lo <= a["event_time"] <= hi]
        if near:
            return {"match": "conversation, same time", "records": [_brief(a) for a in near]}
    return {"match": "conversation", "records": [_brief(a) for a in cands][:20], "total": len(cands)}


def requests(conn, hours=48, source="", q="", limit=200):
    rows = _fetch(conn, hours, 20000, source=source or None)
    items = [_summarise(k, v) for k, v in _group(rows).items()]
    # Responses whose prompt is older than the window are not requests of their own.
    items = [i for i in items if i["has_prompt"]]
    items.sort(key=lambda i: i["start"] or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
    items = items[:CANDIDATES]
    audit = _audit(conn, {i["conversation_id"] for i in items if i["conversation_id"]})
    for i in items:
        lk = _link(i, audit)
        i["purview"] = {"match": lk["match"]}
        if not i["user"] and lk["records"]:
            i["user"] = lk["records"][0]["actor"]      # a transcript names the person only by a hashed ID; the audit record has the sign-in name
        if lk["match"] in ("exact message", "conversation, same time"):
            i["agent"] = next((a["agent"] for a in lk["records"] if a["agent"]), None) or i["agent"]      # Microsoft 365 Copilot names the agent only in the audit record
    if q:
        needle = q.lower()
        items = [i for i in items if needle in " ".join(str(i.get(k) or "") for k in ("user", "source", "prompt", "answer", "conversation_id", "request_id")).lower()]
    items = items[:limit]
    for i in items:
        for k in ("prompt", "answer"):
            i[k] = (i[k][:SNIP] + ("…" if len(i[k]) > SNIP else "")) if i[k] else None
        for k in ("event_ids", "interaction_ids"):
            i.pop(k)
    return items


def request_detail(conn, source_table, conversation_id, request_id, hours=24 * 30):
    if source_table not in SOURCES:
        return None
    rows = _fetch(conn, hours, 5000, conversation=conversation_id, request_id=request_id, source=source_table)
    if not rows:
        return None
    s = _summarise((source_table, conversation_id, request_id), list(rows))
    audit = _audit(conn, {conversation_id} if conversation_id else set())
    s["purview"] = _link(s, audit)
    if not s["user"] and s["purview"]["records"]:
        s["user"] = s["purview"]["records"][0]["actor"]
    if s["purview"]["match"] in ("exact message", "conversation, same time"):
        s["agent"] = next((a["agent"] for a in s["purview"]["records"] if a["agent"]), None) or s["agent"]
    answer_id = s["answer_event_id"]
    s["prompt"] = next((r["text"] for r in sorted(rows, key=lambda r: r["event_time"]) if r["action"] == "prompt" and r["text"]), None)
    s["answer"] = next((r["text"] for r in rows if r["event_id"] == answer_id), None)
    s["timeline"] = [{"event_id": r["event_id"], "time": r["event_time"], "kind": r["action"], "text": (r["text"] or "")[:600] or None,
                      "is_answer": r["event_id"] == answer_id} for r in sorted(rows, key=lambda r: r["event_time"])]
    for k in ("event_ids", "interaction_ids"):
        s.pop(k)
    return s
