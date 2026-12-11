"""Amazon Bedrock AgentCore Runtime demo agent with OpenTelemetry (HTTP contract: GET /ping, POST /invocations on 8080).
Run it through opentelemetry-instrument (AWS Distro for OpenTelemetry) so spans reach CloudWatch (aws/spans), which is
where Microsoft Agent 365 reads agent activity. No model call and no data: it only creates GenAI-style spans per call."""
import os

# Start OpenTelemetry (AWS Distro) before anything else. The runtime may not put console scripts such as
# opentelemetry-instrument on PATH, so initialize it in code; if it fails the agent still serves requests.
try:
    from opentelemetry.instrumentation.auto_instrumentation import initialize
    initialize()
except Exception as exc:  # pragma: no cover
    print(f"opentelemetry init skipped: {exc}", flush=True)
import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from opentelemetry import baggage, context, trace

TRACER = trace.get_tracer("rcp_demo_agent", "1.0.0")
AGENT_NAME = "rcp_demo_agent"
SERVICE_NAME = os.environ.get("OTEL_SERVICE_NAME", AGENT_NAME)
STARTED = time.time()
SESSION_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"


def emit_genai_events(span, session_id, prompt, answer):
    """Agent 365 builds the Activity view from GenAI message events in the runtime log group that carry the trace ID.
    A framework such as Strands emits these itself; this demo agent has no model, so it writes them as log records
    in the OpenTelemetry log-record shape (event name, body, trace and span IDs, session ID)."""
    ctx = span.get_span_context()
    base = {"severityNumber": 9, "flags": 1, "traceId": format(ctx.trace_id, "032x"), "spanId": format(ctx.span_id, "016x"),
            "resource": {"attributes": {"service.name": SERVICE_NAME}}}
    attrs = {"gen_ai.system": "rcp_demo", "gen_ai.agent.name": AGENT_NAME, "session.id": session_id}
    events = (
        ("gen_ai.user.message", {"content": prompt}),
        ("gen_ai.choice", {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": answer}}),
    )
    for name, body in events:
        rec = dict(base, timeUnixNano=time.time_ns(), body=body, attributes=dict(attrs, **{"event.name": name}))
        print(json.dumps(rec), flush=True)


class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/ping":
            return self._send(200, {"status": "Healthy", "time_of_last_update": int(time.time())})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/invocations":
            return self._send(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            body = {}
        prompt = str(body.get("prompt", ""))[:200]
        session_id = self.headers.get(SESSION_HEADER) or "no-session"
        token = context.attach(baggage.set_baggage("session.id", session_id))
        try:
            with TRACER.start_as_current_span(f"invoke_agent {AGENT_NAME}") as span:
                span.set_attribute("gen_ai.operation.name", "invoke_agent")
                span.set_attribute("gen_ai.agent.name", AGENT_NAME)
                span.set_attribute("gen_ai.system", "rcp_demo")
                span.set_attribute("session.id", session_id)
                span.set_attribute("input.chars", len(prompt))
                with TRACER.start_as_current_span("execute_tool word_count") as tool:
                    tool.set_attribute("gen_ai.operation.name", "execute_tool")
                    tool.set_attribute("gen_ai.tool.name", "word_count")
                    tool.set_attribute("session.id", session_id)
                    words = len(prompt.split())
                    tool.set_attribute("tool.result.words", words)
                answer = f"demo agent: {words} words"
                emit_genai_events(span, session_id, prompt, answer)
                print(json.dumps({"event": "invocation", "session": session_id, "words": words}), flush=True)
                self._send(200, {"response": answer, "session": session_id, "uptimeSec": int(time.time() - STARTED)})
        finally:
            context.detach(token)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), H).serve_forever()
