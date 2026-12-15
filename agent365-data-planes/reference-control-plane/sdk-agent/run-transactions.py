"""Run a scripted set of transactions with the Stage C test agent and write the manifest that the control plane is checked against.

Each transaction is one agent.py process, so each gets its own sign-in as the agent identity, its own session ID and its own
token correlation ID. The mix varies the tool, the number of turns and, for a few transactions, ends the last tool call in an
error, so the set is not twenty copies of one call. Needs the same environment variables as agent.py.

Usage: python run-transactions.py --run-id rcp-run-001 [--count 20] [--gap 20] [--manifest manifest-rcp-run-001.jsonl]
Then load the manifest: python ..\\infra\\load-seed.py --host <fqdn> --admin <upn> --manifest <file> --run-id <id>
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = ["lookup_records", "list_accounts", "get_balance"]
FAILING = {5, 14}      # transaction numbers whose last tool call ends in an error (scaled when --count is not 20)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--count", type=int, default=20)
    ap.add_argument("--gap", type=int, default=20, help="seconds between transactions, so each stands alone in time")
    ap.add_argument("--manifest", default=None)
    a = ap.parse_args()
    manifest = a.manifest or f"manifest-{a.run_id}.jsonl"
    if os.path.exists(manifest):
        sys.exit(f"{manifest} already exists; use a new --run-id or remove it.")
    scenarios = {}
    for n in range(1, a.count + 1):
        tx = f"{a.run_id}-tx-{n:02d}"
        fail = n in FAILING
        cmd = [sys.executable, os.path.join(HERE, "agent.py"), "--session", tx, "--tx-id", tx, "--tool", TOOLS[n % len(TOOLS)],
               "--turns", str(1 + n % 3), "--manifest", manifest] + (["--fail"] if fail else [])
        scenarios[tx] = "S1 tool error" if fail else "S1 allowed"
        t0 = time.time()
        r = subprocess.run(cmd, capture_output=True, text=True)
        print(f"{tx}: {'ok' if r.returncode == 0 else 'FAILED'} in {time.time() - t0:.0f}s ({scenarios[tx]})", flush=True)
        if r.returncode:
            print(r.stdout[-400:], r.stderr[-400:])
        if n < a.count:
            time.sleep(a.gap)
    json.dump(scenarios, open(manifest.replace(".jsonl", "-scenarios.json"), "w", encoding="utf-8"), indent=2)
    print(f"manifest: {manifest}")


if __name__ == "__main__":
    main()
