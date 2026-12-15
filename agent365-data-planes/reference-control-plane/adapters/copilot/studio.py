"""Copilot Studio conversations -> raw records (the conversation transcripts that Copilot Studio keeps in Dataverse).

The Graph Copilot interaction export API does not return Copilot Studio agents. Copilot Studio writes every conversation to the
`conversationtranscript` table of the agent's Dataverse environment, and the table can be read with the Dataverse Web API.

Things to know:
  - The control plane's managed identity must be an application user of the environment with the Bot Transcript Viewer role and nothing
    wider (see STAGE-C.md, "Copilot Studio conversations": the admin API that creates the application user gives it System Administrator,
    which must be replaced). That role reads the transcripts of EVERY agent in the environment, and it cannot read the agent table, so the
    agents in scope are named here by ID:
  - RCP_COPILOT_STUDIO_BOTS is a list of agent IDs (GUIDs, comma separated): the ID in the agent's Copilot Studio address (.../bots/<id>/...),
    which also ends the PlatformAgentId of its Purview audit records. It is not the BotId inside a transcript's metadata, which can differ.
    Empty: nothing is read. Only those agents' transcripts are requested, filtered by the server; the agent's name comes from the
    transcript's own metadata (the schema name).
  - Microsoft writes a conversation to its transcript record after 30 minutes without activity, so a conversation appears here at least
    half an hour after its last message. A resumed conversation gets a new record with the same name; a transcript over 1 MB is split.
    Each record is read again when it changes (modifiedon), and each message becomes one record keyed by its content, so a message that
    was already stored is ignored.
  - The transcript's name is the channel conversation ID followed by an underscore and a GUID. The conversation ID is also in the Purview
    CopilotInteraction audit record (CopilotEventData.ConversationId), which is how the two are linked.
  - The person is a hashed ID in the transcript (`from.id`); the sign-in name is resolved from `from.aadObjectId`, which user activities carry.
The text is stored only when RCP_STORE_CONTENT=true (see adapters/copilot/mapping.py).
"""
import datetime as dt
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from adapters import common
from adapters.copilot.mapping import activity_time, is_user_activity

INTERVAL = int(os.environ.get("RCP_COPILOT_STUDIO_POLL_SECONDS", "300"))
DATAVERSE = os.environ.get("RCP_DATAVERSE_URL", "").rstrip("/")
BOTS = [b for b in re.split(r"[,;\s]+", os.environ.get("RCP_COPILOT_STUDIO_BOTS", "")) if b]
LOOKBACK_HOURS = int(os.environ.get("RCP_COPILOT_STUDIO_LOOKBACK_HOURS", "24"))
PAGE = int(os.environ.get("RCP_COPILOT_STUDIO_PAGE", "20"))
GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_since = {}
_upn = {}
STATUS = {"bots": {}, "lastPoll": None, "error": None, "transcripts": 0, "records": 0}


def enabled():
    return bool(DATAVERSE and BOTS)


def _get(url, token):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "Accept": "application/json", "OData-MaxVersion": "4.0",
                                               "Prefer": f"odata.maxpagesize={PAGE}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def _error_text(e):
    body = ""
    try:
        body = e.read().decode("utf-8", "replace")
        body = json.loads(body).get("error", {}).get("message", body)
    except Exception:
        pass
    return f"HTTP {e.code}: {str(body)[:200]}"


_graph = {"token": None, "expires": 0.0}


def _graph_token():
    """One Graph token for all lookups of a poll, renewed shortly before it expires (the identity endpoint is not meant to be asked per person)."""
    if not _graph["token"] or time.time() > _graph["expires"] - 300:
        t = common.credential().get_token("https://graph.microsoft.com/.default")
        _graph.update(token=t.token, expires=float(t.expires_on))
    return _graph["token"]


def _user_upn(aad_id):
    """The sign-in name of a person, for display. A person who no longer exists resolves to None for good. Any other failure raises, so the
    transcript is read again on the next poll: a record stored without the name would differ from the same record stored with it, and the raw
    store, which keys a record by its content, would keep both. Needs User.ReadBasic.All."""
    if aad_id not in _upn:
        try:
            _upn[aad_id] = _get(f"https://graph.microsoft.com/v1.0/users/{aad_id}?$select=userPrincipalName", _graph_token()).get("userPrincipalName")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise RuntimeError("Microsoft Graph user lookup: " + _error_text(e)) from e
            _upn[aad_id] = None
    return _upn[aad_id]


def _json(text):
    try:
        out = json.loads(text or "{}")
        return out if isinstance(out, dict) else {}
    except ValueError:
        return {}


def messages(transcript, bot_id):
    """Flatten one transcript into one record per message activity. A reply belongs to the user message it answers: the one its replyToId
    names, or failing that the latest user message before it (the log is not always in time order)."""
    activities = _json(transcript.get("content")).get("activities") or []
    meta = _json(transcript.get("metadata"))
    # The metadata's BotId is not always the agent ID the transcripts are filtered by, so the name is cut at its last underscore + GUID.
    bot = {"id": str(meta.get("BotId") or bot_id), "name": meta.get("BotName")}
    conversation = re.sub(r"_[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", "", transcript.get("name") or "", flags=re.I)
    floor = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    msgs = sorted((a for a in activities if a.get("type") == "message"), key=lambda a: activity_time(a) or floor)
    user_ids = {a.get("id") for a in msgs if is_user_activity(a) and a.get("id")}
    out, latest = [], "start"
    for a in msgs:
        who = a.get("from") or {}
        if is_user_activity(a):
            latest = turn = a.get("id") or latest
        else:
            turn = a.get("replyToId") if a.get("replyToId") in user_ids else latest
        slim = {k: a[k] for k in ("id", "type", "timestamp", "timestampMs", "from", "channelId", "text", "textFormat", "attachments", "replyToId", "name") if k in a}
        rec = {"_source": "copilotStudioTranscript", "_bot": bot, "_conversation": conversation, "_transcriptId": transcript.get("conversationtranscriptid"),
               "_turnId": turn, "activity": slim}
        if is_user_activity(a) and who.get("aadObjectId"):
            rec["_userUpn"] = _user_upn(who["aadObjectId"])
        out.append(rec)
    return out


def _poll_bot(bot_id, token):
    """The messages of the conversations of one agent that changed since the last poll. Returns (items, transcripts seen)."""
    since = _since.get(bot_id) or (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=LOOKBACK_HOURS))
    flt = f"_bot_conversationtranscriptid_value eq {bot_id} and modifiedon gt {since:%Y-%m-%dT%H:%M:%SZ}"
    url = (f"{DATAVERSE}/api/data/v9.2/conversationtranscripts?$select=conversationtranscriptid,name,content,metadata,modifiedon"
           f"&$filter={urllib.parse.quote(flt, safe='')}&$orderby={urllib.parse.quote('modifiedon asc')}")
    items, seen, newest = [], 0, since
    while url:
        page = _get(url, token)
        for t in page.get("value", []):
            seen += 1
            items += [(m, None) for m in messages(t, bot_id)]
            stamp = (t.get("modifiedon") or "")[:19]
            if stamp:
                newest = max(newest, dt.datetime.fromisoformat(stamp).replace(tzinfo=dt.timezone.utc))
        url = page.get("@odata.nextLink")
    _since[bot_id] = newest - dt.timedelta(minutes=10)
    return items, seen


def _report(items, errors, seen):
    STATUS.update(lastPoll=dt.datetime.now(dt.timezone.utc).isoformat(), transcripts=STATUS["transcripts"] + seen,
                  records=STATUS["records"] + len(items), error="; ".join(errors) or None)
    # Reported under this reader's own name, like the Microsoft 365 Copilot reader, so a failure here does not mark the whole plane as failed.
    common.set_state("copilot-studio", None, "error" if errors and not items else "delivering", STATUS["error"], len(items))
    return items


def fetch():
    """Returns [(record, None)] for the messages of the conversations that changed since the last poll, for the agents in scope."""
    bad = [b for b in BOTS if not GUID.match(b)]
    if bad:
        return _report([], [f"RCP_COPILOT_STUDIO_BOTS takes agent IDs (GUIDs); not an ID: {', '.join(bad)[:120]}"], 0)
    items, errors, seen = [], [], 0
    try:
        token = common.credential().get_token(DATAVERSE + "/.default").token
        for bot_id in BOTS:
            try:
                got, n = _poll_bot(bot_id, token)
                items += got
                seen += n
                if got:
                    STATUS["bots"][bot_id] = (got[0][0].get("_bot") or {}).get("name") or bot_id
            except urllib.error.HTTPError as e:
                errors.append(f"{bot_id}: {_error_text(e)}")
            except Exception as e:
                errors.append(f"{bot_id}: {type(e).__name__}: {str(e)[:160]}")
    except Exception as e:
        errors.append(f"{type(e).__name__}: {str(e)[:160]}")
    return _report(items, errors, seen)
