"""Registry poller: Microsoft Graph -> raw records for the inventory adapter.

The Graph agentRegistry API is being replaced by Agent 365, and returned HTTP 502 in the test tenant (see FINDINGS.md), so the
registry is read from the agent identities and from the Copilot package catalog. Application roles needed by the hosted
identity: AgentIdentity.Read.All and CopilotPackages.Read.All.
"""
import json
import os
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from adapters.common import credential

INTERVAL = int(os.environ.get("RCP_REGISTRY_POLL_SECONDS", "600"))
GRAPH = "https://graph.microsoft.com"


def _pages(url, token):
    while url:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=90) as r:
            body = json.load(r)
        yield from body.get("value", [])
        url = body.get("@odata.nextLink")


def _people(url, token):
    """Owners or sponsors of one agent identity as [{id, name, upn}], or {"error": "HTTP 403"} when the role does not allow the read."""
    try:
        return [{"id": p.get("id"), "name": p.get("displayName"), "upn": p.get("userPrincipalName")}
                for p in _pages(url + "?$select=id,displayName,userPrincipalName", token)]
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}"}


def _with_people(a, token):
    base = f"{GRAPH}/beta/servicePrincipals/{a['id']}"
    return dict(a, _source="agentIdentity", _owners=_people(base + "/owners", token),
                _sponsors=_people(base + "/microsoft.graph.agentIdentity/sponsors", token))


def fetch():
    # The Graph application ID as the resource: the platform caches managed identity tokens per resource name, and a token cached
    # before a role was granted (such as User.ReadBasic.All) would lack it for up to a day.
    token = credential().get_token("00000003-0000-0000-c000-000000000000/.default").token
    items = []
    identities = list(_pages(f"{GRAPH}/beta/servicePrincipals/microsoft.graph.agentIdentity?$top=200", token))
    # Owner and sponsor are what the approved-agent list is reconciled against (Stage D): two small reads per agent identity.
    with ThreadPoolExecutor(max_workers=8) as pool:
        for a in pool.map(lambda x: _with_people(x, token), identities):
            items.append((a, None))
    for p in _pages(f"{GRAPH}/beta/copilot/admin/catalog/packages?$top=999", token):
        # Agents are the packages of type shared or lob, or those carrying an agent identity.
        if p.get("agentIdentityId") or p.get("type") in ("shared", "lob"):
            items.append((dict(p, _source="agentPackage"), None))
    return items
