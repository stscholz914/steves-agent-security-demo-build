"""Database access for the control plane. No password is stored anywhere: the app signs in to PostgreSQL with a
Microsoft Entra token (its managed identity in Azure, your Azure CLI sign-in on your own machine)."""
import os

import psycopg

HOST = os.environ.get("PGHOST", "")
DBNAME = os.environ.get("PGDATABASE", "rcp")
USER = os.environ.get("PGUSER", "")
TENANT = os.environ.get("RCP_TENANT_ID", "")
SCOPE = "https://ossrdbms-aad.database.windows.net/.default"
_cred = None


def _credential():
    global _cred
    if _cred is None:
        from azure.identity import AzureCliCredential, ManagedIdentityCredential
        _cred = ManagedIdentityCredential() if os.environ.get("IDENTITY_ENDPOINT") else AzureCliCredential(tenant_id=TENANT or None)
    return _cred


def connect(autocommit=False):
    """Open a connection. Tokens are cached by azure-identity and refreshed when needed."""
    password = os.environ.get("PGPASSWORD") or _credential().get_token(SCOPE).token
    return psycopg.connect(host=HOST, dbname=DBNAME, user=USER, password=password, sslmode="require",
                           autocommit=autocommit, connect_timeout=15)
