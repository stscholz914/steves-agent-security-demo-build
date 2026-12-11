"""Copilot prompts and answers -> canonical envelope (plane: compliance).

Two sources, one record per message in both:
  copilotInteraction         Microsoft 365 Copilot, from the Graph interaction export API (source CopilotInteractionExport). The person's prompt
                             (interactionType userPrompt) or Copilot's response (aiResponse); the text is in body.content.
  copilotStudioTranscript    A Copilot Studio agent, from the Dataverse conversation transcript (source CopilotStudioTranscript). One message
                             activity of a transcript; the text is in activity.text or in an adaptive card.
The text is removed before storage unless RCP_STORE_CONTENT=true; the record keeps its identifiers, times, app and the names of what Copilot
used, and carries the Prompt tag either way.
"""
import datetime as dt
import os

from adapters.entra.mapping import ts


SOURCES = ("copilotInteraction", "copilotStudioTranscript")


def activity_time(a):
    """When a transcript activity was sent. Copilot Studio writes `timestamp` in epoch seconds; some exports carry `timestampMs`."""
    for key in ("timestampMs", "timestamp"):
        v = a.get(key)
        if isinstance(v, str):
            v = float(v) if v.replace(".", "", 1).isdigit() else ts(v)
        if isinstance(v, dt.datetime):
            return v
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            seconds = v / 1000 if key == "timestampMs" or v > 1e11 else v
            try:
                return dt.datetime.fromtimestamp(seconds, dt.timezone.utc)
            except (ValueError, OverflowError, OSError):
                return None
    return None


def is_user_activity(a):
    """Copilot Studio marks the person with from.role 1 and the agent with 0; some exports spell the roles out."""
    return str(((a.get("from") or {}).get("role"))).lower() in ("1", "user")


def _card_text(node, out):
    if isinstance(node, dict):
        if node.get("type") == "TextBlock" and node.get("text"):
            out.append(str(node["text"]))
        for v in node.values():
            if isinstance(v, (dict, list)):
                _card_text(v, out)
    elif isinstance(node, list):
        for v in node:
            _card_text(v, out)


def activity_text(a):
    """The words of one Copilot Studio message activity: its text, or the text blocks of an adaptive card."""
    text = (a.get("text") or "").strip()
    if text:
        return text
    parts = []
    for att in a.get("attachments") or []:
        _card_text(att.get("content"), parts)
    return "\n".join(parts).strip()


def text_of(r):
    """The words of one message: body.content, or for a response that arrives as an adaptive card, the card's text block."""
    if r.get("_source") == "copilotStudioTranscript":
        return activity_text(r.get("activity") or {})
    import json
    import re
    body = ((r.get("body") or {}).get("content") or "")
    plain = re.sub(r"<[^>]+>", " ", body).strip()
    if plain:
        return plain
    for a in r.get("attachments") or []:
        try:
            card = json.loads(a.get("content") or "")
        except (TypeError, ValueError):
            continue
        for block in card.get("body", []) if isinstance(card, dict) else []:
            if isinstance(block, dict) and block.get("type") == "TextBlock" and block.get("text"):
                return block["text"]
    return ""


def _stable_attachment_ids(r):
    """The export API gives an attachment a new random ID on every read (attachmentId, and the same ID in the body's <attachment id="..."> tag).
    Left alone, the raw store, which keys a record by its content, would keep the same message again on every poll. Number them instead."""
    atts = r.get("attachments")
    if not isinstance(atts, list) or not any(isinstance(a, dict) and a.get("attachmentId") for a in atts):
        return r
    out, body = dict(r), dict(r.get("body") or {})
    content, fixed = body.get("content") or "", []
    for i, a in enumerate(atts, 1):
        if isinstance(a, dict) and a.get("attachmentId"):
            content = content.replace(str(a["attachmentId"]), f"attachment-{i}")
            a = dict(a, attachmentId=f"attachment-{i}")
        fixed.append(a)
    if body:
        out["body"] = dict(body, content=content)
    out["attachments"] = fixed
    return out


def redact(r):
    """Applied to a record before it is keyed and stored: gives volatile IDs a stable value and, unless RCP_STORE_CONTENT=true, drops the text."""
    if r.get("_source") not in SOURCES:
        return r
    if r.get("_source") == "copilotInteraction":
        r = _stable_attachment_ids(r)
    if os.environ.get("RCP_STORE_CONTENT", "false").lower() == "true":
        return r
    out = dict(r)
    removed = []
    if r.get("_source") == "copilotStudioTranscript":
        a = dict(r.get("activity") or {})
        if a.get("text"):
            a.pop("text")
            removed.append("activity.text")
        if any(att.get("content") for att in a.get("attachments") or []):
            a["attachments"] = [{k: v for k, v in att.items() if k != "content"} for att in a["attachments"]]
            removed.append("activity.attachments.content")
        out["activity"] = a
    else:
        if (r.get("body") or {}).get("content"):
            out["body"] = {k: v for k, v in r["body"].items() if k != "content"}
            removed.append("body.content")
        if any(a.get("content") for a in r.get("attachments") or []):
            out["attachments"] = [{k: v for k, v in a.items() if k != "content"} for a in r["attachments"]]
            removed.append("attachments.content")
    if removed:
        out["_redactedKeys"] = removed
    return out


def studio_canonical(r, raw_id, enqueued_time, ingest_time):
    a = r.get("activity") or {}
    user = is_user_activity(a)
    event_time = activity_time(a)
    bot = r.get("_bot") or {}
    label = bot.get("name") or bot.get("id") or "agent"
    stored = bool(activity_text(a))
    who = r.get("_userUpn") or (a.get("from") or {}).get("aadObjectId")
    return {
        "event_id": raw_id, "plane": "compliance", "source_table": "CopilotStudioTranscript", "event_time": event_time, "source_time": event_time,
        "enqueued_time": enqueued_time, "ingest_time": ingest_time,
        "latency_ms": int((ingest_time - event_time).total_seconds() * 1000) if event_time else None,
        "tenant_id": None, "agent_id": None, "blueprint_id": None, "agent_type": "Copilot Studio",
        "user_id": (a.get("from") or {}).get("aadObjectId") if user else None,
        "conversation_id": r.get("_conversation"), "invocation_id": r.get("_turnId"), "correlation_id": r.get("_turnId"),
        "resource": label, "action": "prompt" if user else "response", "operation": "userMessage" if user else "botMessage",
        "outcome": None, "severity": None, "label": None, "actor": who if user else label,
        "summary": f"Copilot Studio {'prompt to' if user else 'response from'} {label} ({a.get('channelId') or ''})".strip(),
        "is_agent": True, "raw_ref": raw_id,
        "ids": {"hasPrompt": user or None, "promptStored": stored if user else None, "hasResponse": (not user) or None,
                "botName": bot.get("name"), "botId": bot.get("id"), "turnId": r.get("_turnId"), "activityId": a.get("id"),
                "channel": a.get("channelId"), "transcriptId": r.get("_transcriptId"), "userUpn": r.get("_userUpn")},
    }


def to_canonical(r, raw_id, enqueued_time, ingest_time):
    if r.get("_source") == "copilotStudioTranscript":
        return studio_canonical(r, raw_id, enqueued_time, ingest_time)
    kind = r.get("interactionType") or ""
    prompt = kind == "userPrompt"
    stored = bool(text_of(r))
    event_time = ts(r.get("createdDateTime"))
    sender = r.get("from") or {}
    actor = ((sender.get("user") or {}).get("displayName") or (sender.get("application") or {}).get("displayName") or r.get("_userUpn"))
    contexts = [c.get("displayName") or c.get("contextType") for c in r.get("contexts") or [] if isinstance(c, dict)]
    return {
        "event_id": raw_id, "plane": "compliance", "source_table": "CopilotInteractionExport", "event_time": event_time, "source_time": event_time,
        "enqueued_time": enqueued_time, "ingest_time": ingest_time,
        "latency_ms": int((ingest_time - event_time).total_seconds() * 1000) if event_time else None,
        "tenant_id": None, "agent_id": None, "blueprint_id": None, "agent_type": "Microsoft 365 Copilot", "user_id": r.get("_userId"),
        "conversation_id": r.get("sessionId"), "invocation_id": r.get("requestId"), "correlation_id": r.get("requestId"),
        "resource": r.get("appClass"), "action": "prompt" if prompt else "response", "operation": kind or "interaction",
        "outcome": None, "severity": None, "label": None, "actor": actor,
        "summary": f"Copilot {'prompt' if prompt else 'response'} in {r.get('conversationType') or 'app'} ({r.get('appClass') or ''})".strip(),
        "is_agent": True, "raw_ref": raw_id,
        "ids": {"hasPrompt": prompt or None, "promptStored": stored if prompt else None, "hasResponse": (not prompt) or None,
                "appClass": r.get("appClass"), "conversationType": r.get("conversationType"), "interactionId": r.get("id"),
                "contexts": contexts or None, "userUpn": r.get("_userUpn")},
    }
