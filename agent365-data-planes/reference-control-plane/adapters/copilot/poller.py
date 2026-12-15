"""Microsoft 365 Copilot interactions -> raw records (the Copilot interaction export API in Microsoft Graph).

GET /copilot/users/{id}/interactionHistory/getAllEnterpriseInteractions returns what a person asked Microsoft 365 Copilot (BizChat,
Teams, Word, Outlook, ...) and what Copilot answered, with the app, the session and the files or meetings it used. It is the one
documented unattended route to Copilot prompt text.

Things to know (from Microsoft's documentation, and what we saw):
  - Application permission AiEnterpriseInteraction.Read.All only. Delegated access is not supported.
  - The user needs a Microsoft 365 Copilot licence with the Graph-grounded chat service plan.
  - One user per call, so the people in scope are named in RCP_COPILOT_USERS (user principal names or object IDs). Nothing is read
    for anyone else. In a shared tenant keep the list to people who agreed.
  - It does not return interactions in agents built with Copilot Studio. No change feed, so each poll re-reads a short overlap and the
    raw store ignores records it already has.
The prompt and response text is stored only when RCP_STORE_CONTENT=true (see adapters/copilot/mapping.py).
"""
import datetime as dt
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from adapters import common

INTERVAL = int(os.environ.get("RCP_COPILOT_POLL_SECONDS", "300"))
USERS = [u.strip() for u in os.environ.get("RCP_COPILOT_USERS", "").split(",") if u.strip()]
LOOKBACK_HOURS = int(os.environ.get("RCP_COPILOT_LOOKBACK_HOURS", "24"))
GRAPH = "https://graph.microsoft.com"
_since = {}
STATUS = {"users": len(USERS), "lastPoll": None, "error": None, "records": 0, "perUser": {}}


def enabled():
    return bool(USERS)


def _get(url, token):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)


def _error_text(e):
    body = ""
    try:
        body = e.read().decode("utf-8", "replace")
        body = json.loads(body).get("error", {}).get("message", body)
    except Exception:
        pass
    return f"HTTP {e.code}: {str(body)[:160]}"


def fetch():
    """Returns [(record, None)] for the interactions of the users in scope that were not seen on an earlier poll."""
    # A resource string of its own: the platform caches managed identity tokens per resource string for up to a day, so a token cached
    # before this role was granted (under the usual Graph strings) would lack it. A trailing slash is a different cache entry.
    token = common.credential().get_token(os.environ.get("RCP_COPILOT_TOKEN_SCOPE", "https://graph.microsoft.com//.default")).token
    items, errors = [], []
    for user in USERS:
        try:
            who = _get(f"{GRAPH}/v1.0/users/{urllib.parse.quote(user)}?$select=id,userPrincipalName", token)
            since = _since.get(who["id"]) or (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=LOOKBACK_HOURS))
            until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)
            # The API wants a range: both bounds. A filter with only a lower bound is refused ("Missing 'createdDateTime' value").
            flt = urllib.parse.quote(f"createdDateTime gt {since:%Y-%m-%dT%H:%M:%SZ} and createdDateTime lt {until:%Y-%m-%dT%H:%M:%SZ}", safe="")
            url = f"{GRAPH}/v1.0/copilot/users/{who['id']}/interactionHistory/getAllEnterpriseInteractions?$filter={flt}&$top=100"
            newest, n = since, 0
            while url:
                page = _get(url, token)
                for it in page.get("value", []):
                    items.append((dict(it, _source="copilotInteraction", _userId=who["id"], _userUpn=who.get("userPrincipalName")), None))
                    n += 1
                    t = (it.get("createdDateTime") or "")[:19]
                    if t:
                        newest = max(newest, dt.datetime.fromisoformat(t).replace(tzinfo=dt.timezone.utc))
                url = page.get("@odata.nextLink")
            _since[who["id"]] = newest - dt.timedelta(minutes=10)      # re-read a short overlap; stored records are ignored by key
            STATUS["perUser"][user] = f"ok, {n} read"
        except urllib.error.HTTPError as e:
            STATUS["perUser"][user] = _error_text(e)
            errors.append(f"{user}: {STATUS['perUser'][user]}")
    STATUS.update(lastPoll=dt.datetime.now(dt.timezone.utc).isoformat(), records=STATUS["records"] + len(items), error="; ".join(errors) or None)
    common.set_state("copilot-interactions", None, "error" if errors and not items else "delivering", STATUS["error"], len(items))
    return items
