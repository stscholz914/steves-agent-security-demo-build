"""Delete one plane's stored records and reset its read position, so the adapter reads the source again.

Use it after a change in what is allowed into the stores (for example a new redaction rule). It signs in as the database's
Microsoft Entra administrator (your Azure CLI sign-in). The web app's own role cannot delete, on purpose.
Usage: python purge-plane.py --host <fqdn> --admin <upn> --plane execution [--db rcp]
       python purge-plane.py --host <fqdn> --admin <upn> --plane entra --feed loganalytics [--db rcp]
The source must still hold the records (an Event Hub keeps them for its retention period, 24 hours here).
With --feed, only the records that came through that feed are deleted and the read position is left alone. Use it after the Entra plane
goes back from the Log Analytics route to the Event Hub, so the same events are not held twice (STAGE-B.md, "An alternative").
"""
import argparse
import shutil
import subprocess
import sys

import psycopg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--admin", required=True)
    ap.add_argument("--plane", required=True, choices=["entra", "execution", "security", "compliance", "inventory"])
    ap.add_argument("--db", default="rcp")
    ap.add_argument("--feed", choices=["loganalytics"],
                    help="delete only the records that came through this feed (the Entra Log Analytics reader tags its records), keep the read position")
    a = ap.parse_args()
    if a.feed and a.plane != "entra":
        sys.exit("--feed applies to the entra plane only.")
    az = shutil.which("az.cmd") or shutil.which("az")
    t = subprocess.run([az, "account", "get-access-token", "--resource-type", "oss-rdbms", "--query", "accessToken", "-o", "tsv"],
                       capture_output=True, text=True)
    if t.returncode:
        sys.exit("Could not get an Entra token: " + t.stderr[-300:])
    with psycopg.connect(host=a.host, dbname=a.db, user=a.admin, password=t.stdout.strip(), sslmode="require", autocommit=False) as conn:
        if a.feed:
            c = conn.execute("DELETE FROM canonical_event WHERE plane = %s AND raw_ref IN "
                             "(SELECT raw_id FROM raw_event WHERE plane = %s AND payload->>'_via' = %s)", (a.plane, a.plane, a.feed)).rowcount
            r = conn.execute("DELETE FROM raw_event WHERE plane = %s AND payload->>'_via' = %s", (a.plane, a.feed)).rowcount
            conn.commit()
            print(f"deleted {c} canonical and {r} raw records of plane {a.plane} that came through {a.feed}; read position kept")
            return
        c = conn.execute("DELETE FROM canonical_event WHERE plane = %s", (a.plane,)).rowcount
        r = conn.execute("DELETE FROM raw_event WHERE plane = %s", (a.plane,)).rowcount
        conn.execute("UPDATE adapter_state SET last_enqueued_time = NULL, records_seen = 0 WHERE plane = %s", (a.plane,))
        conn.commit()
    print(f"deleted {c} canonical and {r} raw records for plane {a.plane}; read position reset")


if __name__ == "__main__":
    main()
