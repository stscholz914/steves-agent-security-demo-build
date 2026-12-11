"""Purview poller: Office 365 Management Activity API -> raw records for the compliance adapter.

The hosted identity starts its own subscriptions (they belong to the calling app; a repeat start is harmless). Content can take
up to 12 hours to appear the first time, and each blob carries the time it became available, which is the delay worth measuring.
"""
import datetime as dt
import json
import os
import re
import urllib.error
import urllib.request

from adapters.common import credential
from adapters.entra.mapping import ts

TENANT = os.environ.get("RCP_TENANT_ID", "")
INTERVAL = int(os.environ.get("RCP_PURVIEW_POLL_SECONDS", "300"))
CONTENT_TYPES = [c for c in os.environ.get("RCP_PURVIEW_CONTENT_TYPES", "Audit.General,DLP.All").split(",") if c]
SCOPE = re.compile(os.environ.get("RCP_AGENT_REGEX", "Agent365"), re.I)
# People whose Microsoft 365 Copilot prompts are read (RCP_COPILOT_USERS): their Copilot interaction audit records are kept too, so each
# one can be linked to the prompt records that the export API returns.
COPILOT_USERS = {u.strip().lower() for u in os.environ.get("RCP_COPILOT_USERS", "").split(",") if u.strip()}
BASE = f"https://manage.office.com/api/v1.0/{TENANT}/activity/feed"
_started, _seen = False, set()


def _get(url, token):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):    # no content in the window, or the subscription is not ready yet
            return []
        raise


def reset():
    _seen.clear()


def fetch():
    global _started
    token = credential().get_token("https://manage.office.com/.default").token
    if not _started:
        for ct in CONTENT_TYPES:
            try:
                urllib.request.urlopen(urllib.request.Request(f"{BASE}/subscriptions/start?contentType={ct}", data=b"", method="POST",
                                                              headers={"Authorization": f"Bearer {token}", "Content-Length": "0"}), timeout=60)
            except urllib.error.HTTPError:
                pass
        _started = True
    end = dt.datetime.now(dt.timezone.utc)
    start = end - dt.timedelta(hours=23)
    items = []
    for ct in CONTENT_TYPES:
        listing = _get(f"{BASE}/subscriptions/content?contentType={ct}&startTime={start:%Y-%m-%dT%H:%M:%S}&endTime={end:%Y-%m-%dT%H:%M:%S}", token)
        for blob in listing or []:
            if blob["contentId"] in _seen:
                continue
            available = ts(blob.get("contentCreated")) or end
            for rec in _get(blob["contentUri"], token) or []:
                # The feed is tenant-wide: keep the records for the agents in scope (RCP_AGENT_REGEX).
                if SCOPE.search(json.dumps(rec, default=str)) or (
                        rec.get("Operation") == "CopilotInteraction" and str(rec.get("UserId") or "").lower() in COPILOT_USERS):
                    items.append((rec, available))
            _seen.add(blob["contentId"])
    return items
