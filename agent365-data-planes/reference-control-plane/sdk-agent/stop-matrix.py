"""Stop matrix for a containment drill: what still works for an agent identity after it was disabled?

Run `before` just before the drill, and `after` repeatedly once the identity has been disabled. It never changes anything.

  python stop-matrix.py before --token-file <path outside the repo>     # gets a token now and saves it (keep the file private)
  python stop-matrix.py after  --token-file <path>                      # tests what a disabled identity can still do

What `after` reports, each with a time:
  new token       can the agent still get a NEW token (the two-step exchange with its blueprint)? A disabled identity should be refused.
  token already issued   is the token it held BEFORE the disable still accepted? (A Graph call: 401 = refused, 403 = accepted but not allowed,
                  200 = accepted.) Tokens are valid until they expire, whatever happens to the identity.
Same environment variables as agent.py.
"""
import argparse
import base64
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent  # noqa: E402

GRAPH = "https://graph.microsoft.com"


def resolver():
    tenant, aid, bp = (os.environ.get(k) for k in ("AGENT365_OBS_TENANT_ID", "AGENT365_OBS_AGENT_ID", "AGENT365_OBS_BLUEPRINT_CLIENT_ID"))
    if not (tenant and aid and bp):
        sys.exit("Set AGENT365_OBS_TENANT_ID, AGENT365_OBS_AGENT_ID and AGENT365_OBS_BLUEPRINT_CLIENT_ID.")
    r = agent.TokenResolver(tenant, aid, bp, agent.blueprint_secret())
    return r


def graph_token(r):
    """A Graph token for the agent identity (the same exchange, a different scope)."""
    t1 = r._post({"client_id": r.blueprint_id, "client_secret": r.secret, "scope": agent.FMI_SCOPE, "grant_type": "client_credentials", "fmi_path": r.agent_id})
    t2 = r._post({"client_id": r.agent_id, "client_assertion": t1["access_token"], "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                  "scope": f"{GRAPH}/.default", "grant_type": "client_credentials"})
    return t2["access_token"]


def expiry(token):
    claims = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))
    return dt.datetime.fromtimestamp(claims["exp"], dt.timezone.utc)


def call_graph(token):
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{GRAPH}/v1.0/organization?$select=id", headers={"Authorization": "Bearer " + token}), timeout=30) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["before", "after"])
    ap.add_argument("--token-file", required=True)
    a = ap.parse_args()
    r = resolver()
    now = dt.datetime.now(dt.timezone.utc)
    if a.mode == "before":
        tok = graph_token(r)
        json.dump({"token": tok, "savedAt": now.isoformat()}, open(a.token_file, "w"))
        print(f"[{now:%H:%M:%S}] token saved, expires {expiry(tok):%H:%M:%S} UTC, Graph call with it: HTTP {call_graph(tok)}")
        return
    saved = json.load(open(a.token_file))
    try:
        graph_token(r)
        new = "STILL ISSUED"
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        new = f"refused (HTTP {e.code}, {json.loads(body).get('error_description', body)[:90].splitlines()[0] if body.startswith('{') else body[:90]})"
    old = call_graph(saved["token"])
    print(f"[{now:%H:%M:%S}] new token: {new}")
    print(f"[{now:%H:%M:%S}] token issued before the disable (expires {expiry(saved['token']):%H:%M:%S} UTC): Graph HTTP {old} "
          f"({'refused' if old == 401 else 'still accepted by the resource'})")


if __name__ == "__main__":
    main()
