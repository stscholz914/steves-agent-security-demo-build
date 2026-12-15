"""Create the schema and the database role for the web app's managed identity. Run by 50-deploy-core.ps1.

It signs in to PostgreSQL as the server's Microsoft Entra administrator (your Azure CLI sign-in). No password exists.
Usage: python init-db.py --host <fqdn> --admin <upn> --app <web app name> --schema-dir <folder with the .sql files>
"""
import argparse
import subprocess
import shutil
import sys

import psycopg


def token():
    az = shutil.which("az.cmd") or shutil.which("az")
    out = subprocess.run([az, "account", "get-access-token", "--resource-type", "oss-rdbms", "--query", "accessToken", "-o", "tsv"],
                         capture_output=True, text=True)
    if out.returncode:
        sys.exit("Could not get an Entra token for PostgreSQL: " + out.stderr[-300:])
    return out.stdout.strip()


def connect(host, db, user, pw):
    return psycopg.connect(host=host, dbname=db, user=user, password=pw, sslmode="require", autocommit=True, connect_timeout=20)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--admin", required=True)
    ap.add_argument("--app", required=True)
    ap.add_argument("--schema-dir", required=True)
    ap.add_argument("--db", default="rcp")
    a = ap.parse_args()
    pw = token()

    # The Entra role for the app's managed identity is created from the 'postgres' database.
    with connect(a.host, "postgres", a.admin, pw) as conn:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (a.app,)).fetchone()
        if not exists:
            conn.execute("SELECT * FROM pgaadauth_create_principal(%s, false, false)", (a.app,))
            print(f"created database role for {a.app}")
        else:
            print(f"database role for {a.app} already exists")

    with connect(a.host, a.db, a.admin, pw) as conn:
        import glob, os
        files = sorted(glob.glob(os.path.join(a.schema_dir, "*.sql")))
        for f in files:
            conn.execute(open(f, encoding="utf-8").read())
        print(f"schema applied ({len(files)} files)")
        role = '"' + a.app.replace('"', '""') + '"'
        conn.execute(f"GRANT CONNECT ON DATABASE {a.db} TO {role}")
        conn.execute(f"GRANT USAGE ON SCHEMA public TO {role}")
        conn.execute(f"GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO {role}")
        conn.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE ON TABLES TO {role}")
        print(f"granted read, insert and update on the control plane tables to {a.app} (no delete, no DDL)")

        # The access log is append-only for the app: it can add rows and read them, nothing else.
        conn.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON access_log FROM {role}")
        conn.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}")
        print(f"{a.app} can add to and read access_log, but not change or delete it")

        # Stage D inputs (approved list, scripted transactions) are loaded by people and scripts. The app only reads them.
        for table in ("approved_list", "approved_agent", "scripted_run", "scripted_transaction"):
            conn.execute(f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON {table} FROM {role}")
        print(f"{a.app} can read the approved list and scripted transactions, but not change them")

        # Database audit trail (pgaudit). It needs the server setup done by 50-deploy-core.ps1 (a library and a restart).
        # The app's identity only reads and writes the tables, so it logs DDL and role changes. Every statement run by the
        # administrator (a person at a SQL prompt) is logged in full.
        try:
            conn.execute("CREATE EXTENSION IF NOT EXISTS pgaudit")
            adm = '"' + a.admin.replace('"', '""') + '"'
            conn.execute(f"ALTER DATABASE {a.db} SET pgaudit.log = 'ddl,role'")
            conn.execute(f"ALTER ROLE {adm} SET pgaudit.log = 'read,write,ddl,role'")
            print(f"pgaudit on: administrator {a.admin} logs reads and writes, everyone else logs DDL and role changes")
        except psycopg.Error as e:
            print("pgaudit not enabled (" + str(e).strip().splitlines()[0] + "). Run 50-deploy-core.ps1 without -SkipAudit.")


if __name__ == "__main__":
    main()
