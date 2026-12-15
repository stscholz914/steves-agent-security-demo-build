"""A small Agent 365 SDK agent for the Reference Control Plane (Stage C).

It makes no model call and holds no data. It runs one scripted transaction the way a real agent would, so every plane has
something to show: it signs in as its own Microsoft Entra agent identity (plane 1), emits OpenTelemetry spans to the Agent 365
backend and to your Application Insights (plane 2), and its activity reaches the Purview audit feed (plane 4). The registry
(plane 5) and the Defender agent inventory (plane 3) already list the agent.

Configuration (environment variables, or a .env file next to this script):
  AGENT365_OBS_TENANT_ID                 tenant ID
  AGENT365_OBS_AGENT_ID                  the agent IDENTITY's client ID (not the blueprint, not a service principal ID)
  AGENT365_OBS_BLUEPRINT_CLIENT_ID       the blueprint's client ID
  AGENT365_OBS_BLUEPRINT_CLIENT_SECRET   the blueprint's client secret (do not commit it)
  APPLICATIONINSIGHTS_CONNECTION_STRING  where spans go besides Agent 365 (your own Azure Monitor)
On Windows, when the blueprint secret is not set, it is read from the file the Agent 365 CLI wrote (A365_GENERATED_CONFIG),
where the CLI keeps it protected for your Windows user.

Usage: python agent.py [--turns 3] [--session <id>]
Stage D adds --tx-id, --tool, --fail, --user-id and --manifest. run-transactions.py uses them to script many transactions and to
write the ground truth (session, times, token correlation ID) that the control plane joins against.
"""
import argparse
import base64
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid

OBSERVABILITY_SCOPE = "api://9b975845-388f-4429-889e-eab1ef63949c/.default"   # the Agent 365 observability resource
FMI_SCOPE = "api://AzureADTokenExchange/.default"


def load_dotenv():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def blueprint_secret():
    if os.environ.get("AGENT365_OBS_BLUEPRINT_CLIENT_SECRET"):
        return os.environ["AGENT365_OBS_BLUEPRINT_CLIENT_SECRET"]
    cfg_path = os.environ.get("A365_GENERATED_CONFIG")
    if not cfg_path or os.name != "nt":
        sys.exit("Set AGENT365_OBS_BLUEPRINT_CLIENT_SECRET (or A365_GENERATED_CONFIG on Windows).")
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    raw = base64.b64decode(json.load(open(cfg_path, encoding="utf-8-sig"))["agentBlueprintClientSecret"])
    src = Blob(len(raw), ctypes.cast(ctypes.create_string_buffer(raw, len(raw)), ctypes.POINTER(ctypes.c_char)))
    out = Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
        sys.exit("Could not unprotect the blueprint secret: it only opens for the Windows user that ran the Agent 365 CLI.")
    secret = ctypes.string_at(out.pbData, out.cbData).decode("utf-8")
    ctypes.windll.kernel32.LocalFree(out.pbData)
    return secret


class TokenResolver:
    """App-only token for the agent identity, for the Agent 365 observability resource (the same two-step exchange as
    the Stage B sign-in: blueprint secret -> exchange token with fmi_path = agent ID -> agent token). Cached until a minute
    before it expires. The exporter calls this synchronously from its own thread."""

    def __init__(self, tenant, agent_id, blueprint_id, secret):
        self.tenant, self.agent_id, self.blueprint_id, self.secret = tenant, agent_id, blueprint_id, secret
        self._tok, self._exp, self._lock = None, 0.0, threading.Lock()
        self.signins = 0
        self.correlation_id = None        # sent on the token request that produces the observability token

    def _post(self, fields, correlation_id=None):
        url = f"https://login.microsoftonline.com/{self.tenant}/oauth2/v2.0/token"
        # client-request-id is the correlation ID Entra records on the sign-in, so the caller can know it in advance.
        headers = {"client-request-id": correlation_id, "return-client-request-id": "true"} if correlation_id else {}
        with urllib.request.urlopen(urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(), headers=headers), timeout=30) as r:
            return json.load(r)

    def __call__(self, agent_id=None, tenant_id=None):
        with self._lock:
            if self._tok and time.time() < self._exp - 60:
                return self._tok
            t1 = self._post({"client_id": self.blueprint_id, "client_secret": self.secret, "scope": FMI_SCOPE,
                             "grant_type": "client_credentials", "fmi_path": self.agent_id})
            t2 = self._post({"client_id": self.agent_id, "client_assertion": t1["access_token"],
                             "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                             "scope": OBSERVABILITY_SCOPE, "grant_type": "client_credentials"}, self.correlation_id)
            self._tok, self._exp = t2["access_token"], time.time() + int(t2.get("expires_in", 3600))
            self.signins += 1
            return self._tok


def main():
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--turns", type=int, default=3)
    ap.add_argument("--session", default=None)
    ap.add_argument("--tx-id", default=None, help="transaction label written to every span and to the manifest")
    ap.add_argument("--tool", default="lookup_records")
    ap.add_argument("--fail", action="store_true", help="the last tool call ends in an error (an expected failure)")
    ap.add_argument("--user-id", default=os.environ.get("RCP_ACT_AS_USER_ID"), help="object ID of the user the agent acts for")
    ap.add_argument("--manifest", default=None, help="append one JSON line describing this transaction")
    ap.add_argument("--prompt", action="append", help="what the 'person' asks; repeat for several turns (default: three sample questions)")
    ap.add_argument("--flush-wait", type=int, default=3, help="seconds to wait after flushing, before the process exits")
    args = ap.parse_args()
    tenant, agent_id, blueprint = (os.environ.get(k) for k in ("AGENT365_OBS_TENANT_ID", "AGENT365_OBS_AGENT_ID", "AGENT365_OBS_BLUEPRINT_CLIENT_ID"))
    if not (tenant and agent_id and blueprint):
        sys.exit("Set AGENT365_OBS_TENANT_ID, AGENT365_OBS_AGENT_ID and AGENT365_OBS_BLUEPRINT_CLIENT_ID.")
    resolver = TokenResolver(tenant, agent_id, blueprint, blueprint_secret())
    resolver.correlation_id = str(uuid.uuid4())

    from microsoft.opentelemetry import use_microsoft_opentelemetry
    # The SDK's default sampler keeps about 5 traces per second and drops the rest without saying so; in short-lived runs it
    # dropped roughly one transaction in six before either destination saw it (see FINDINGS.md). Keep everything unless asked.
    if not os.environ.get("RCP_KEEP_SDK_SAMPLER"):
        os.environ.setdefault("OTEL_TRACES_SAMPLER", "parentbased_always_on")
    from microsoft.opentelemetry.a365.core import (AgentDetails, BaggageBuilder, ExecuteToolScope, InvokeAgentScope,
                                                   InvokeAgentScopeDetails, Request, ToolCallDetails)
    use_microsoft_opentelemetry(
        enable_a365=True, a365_enable_observability_exporter=True, a365_use_s2s_endpoint=True, a365_token_resolver=resolver,
        enable_azure_monitor=bool(os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING")),
        azure_monitor_connection_string=os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING"),
    )
    details = AgentDetails(agent_id=agent_id, agent_name=os.environ.get("AGENT365_OBS_AGENT_NAME", "rcp-test-agent"), agent_description="Reference Control Plane test agent",
                           agent_blueprint_id=blueprint, tenant_id=tenant)
    session = args.session or f"rcp-session-{uuid.uuid4().hex[:12]}"
    tx_id = args.tx_id or session
    resolver()   # sign in now, so the token request (and its correlation ID) happens before the first span
    started_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    print(f"agent {agent_id[:8]} session {session} start {started_iso} token correlation {resolver.correlation_id}")
    questions = args.prompt or ["list the open tasks for the finance team", "summarize this week's approved invoices", "who owns the quarterly report"]
    for i in range(args.turns):
        prompt = questions[i % len(questions)]
        failing = args.fail and i == args.turns - 1
        baggage = (BaggageBuilder().tenant_id(tenant).agent_id(agent_id).custom_attribute("rcp.tx.id", tx_id)
                   .custom_attribute("rcp.token.correlation_id", resolver.correlation_id))
        if args.user_id:
            baggage = baggage.user_id(args.user_id)
        with baggage.build():
            request = Request(content=prompt, session_id=session, conversation_id=session)
            with InvokeAgentScope.start(request, InvokeAgentScopeDetails(), details):
                time.sleep(0.2)
                tool = ExecuteToolScope.start(request, ToolCallDetails(tool_name=args.tool, arguments={"query": prompt}, description="Scripted tool call"), details)
                with tool:
                    time.sleep(0.15)
                    if failing:
                        tool.record_error(RuntimeError("scripted tool failure"))
        print(f"  turn {i + 1} done: invoke_agent + execute_tool {args.tool}" + (" (error)" if failing else ""))
    # Flush before exit: both exporters send in batches.
    from opentelemetry import trace
    trace.get_tracer_provider().force_flush()
    time.sleep(args.flush_wait)
    print(f"done {time.strftime('%H:%M:%S', time.gmtime())} UTC; token exchanges {resolver.signins}")
    if args.manifest:
        row = {"tx_id": tx_id, "session_id": session, "agent_id": agent_id, "blueprint_id": blueprint, "tool": args.tool, "turns": args.turns,
               "expect_outcome": "failure" if args.fail else "success", "started_at": started_iso,
               "ended_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "token_correlation_id": resolver.correlation_id, "user_id": args.user_id}
        with open(args.manifest, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    main()
